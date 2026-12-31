"""Classify visible prose after markup and capability identities are resolved."""
import re
from markdownlinks import document_blocks, mask_urls, visible_text


# Identify progress at clause level. Scope, completion and counts can appear
# on either side of the action, or in an adjacent cell of the same row.
SAMPLE_CHECK = r'(?:抽查|抽样(?:检查|核查|审核|分析|验证))'
REVIEW_ACTIVITY = re.compile(rf'审阅|审查|阅读|复核|{SAMPLE_CHECK}|\breview(?:ed|ing)?\b', re.I)
# A check with an object may be the operation being documented. Restrictive
# adverbs and sampling rates alone do not turn it into a progress report.
CHECK_OPERATION = re.compile(rf'{SAMPLE_CHECK}|^(?:仅|只)?(?:检查|核查|校验|验证|分析|核对)')
CHECK_REPORT = re.compile(r'(?:已经?|完成|做|作|进行|进度|尚未|待)了?$|^(?:本次|此次|目前)(?:仅|只)?$')
CHECK_SCOPE = re.compile(r'(?:少?部分|全部|所有)?(?:源代码|源码|源文件|整个模块|入口文件)|'
                         r'(?:少?部分|少量|若干|几个|个)(?:文件|模块|目录)')
REVIEW_GAP = re.compile(r'(?:目前|本次)?(?:仍然?|尚|还|暂)?未能?(?:完全|全部|全面)?覆盖')
GAP_LABEL = re.compile(REVIEW_GAP.pattern + r'(?:以下|如下|下列)?(?:的?(?:内容|范围|事项|部分|分支|场景|逻辑|流程|路径))?')
GAP_LIST_LEAD = re.compile(GAP_LABEL.pattern + r'\s*[:：]\s*$')
GAP_SUBJECT = re.compile(r'(?:的(?:分支|逻辑|流程|场景|路径)|(?:全部|所有|整个).+|源码|源文件|模块)$')
REVIEW_CONTEXT = re.compile(REVIEW_ACTIVITY.pattern + r'|进度|覆盖率|[已未待][审阅](?=\s*(?:\d|\W|$))|'
                            r'\b(?:unreviewed|sampled|sampling only|checked)\b', re.I)
REVIEW_SCOPE = re.compile(r'文件|模块|源码|源代码|实现|功能点|全量|整体|\b(?:files?|modules?|code|implementation)\b', re.I)
REVIEW_STATE = re.compile(r'未审|未完|未读|未覆盖|未纳入|尚未|待审|剩[下余]|其余|还剩|后续|下一轮|'
                          r'\b(?:pending|remaining|left|incomplete|partially|not yet)\b', re.I)
REVIEW_RESULT = re.compile(r'已(?:经)?|仅|只|抽样|完[成毕]|进度|覆盖率|\b(?:reviewed|sampled|completed?)\b', re.I)
REVIEW_LEAD = re.compile(r'(?:目前|本次|现在|仍|还|暂|尚|仅|只)*(?:未|待|剩余|其余|还剩|后续)|'
                         r'(?:the )?(?:remaining|pending|not yet)\b', re.I)
REVIEW_WORK = re.compile(r'(?:分析|审阅|审查|核查|检查|通读|梳理|验证|复核|核对|覆盖|审|读)(?:工作|完毕|完成)?$|'
                         r'\b(?:review|reviewed|checked|completed?|sample)\b', re.I)
GUARD_ACTION = r'(?:拒绝|提示|阻止|禁止|跳过|终止)'
BEHAVIOR = re.compile(r'(?:^|并且?|后|再|时|则|会|将|应当|需要|必须)'
                      rf'(?:返回|抛出|报错|输出|上报|上传|写入|保存|存储|发送|生成|触发|通知|回滚|{GUARD_ACTION})|'
                      r'\b(?:returns?|raises?|throws?|emits?|saves?|writes?|sends?)\b', re.I)
# A guard can be conditional on the coverage gap itself, even after a list.
GAP_GUARD = re.compile(rf'(?:时|则|会|将|应当|需要|必须){GUARD_ACTION}')
CLAUSE_LEAD = re.compile(r'^(?:按|依据|根据|基于|若|如果|当|每)(?=\S)|(?<!超)时(?=\w{2,})')
# Consume the complete measurement before classifying its surroundings.
# Keep actions separate: "检查 2 个文件" can describe a business operation.
PROPORTION = re.compile(r'(?P<part>\d+(?:\.\d+)?)\s*(?:[%％]|(?:[/／]|(?:out\s+)?of(?:\s+the)?)\s*(?P<total>\d+))', re.I)
REVIEW_MEASURE = re.compile(
    r'(?:(?:其中|另有|(?<!当)前|后|头|大?约为?|近|将近|about|roughly|approximately)\s*)*'
    r'(?P<amount>\d+|%|[一二两三四五六七八九十百千万]+(?=\s*[个项处份次条]))'
    r'(?:\s*[个项处份次条])?(?:\s*(?:的\s*)?(?:源?文件|源代码|源码|(?:source\s+)?files?\b))?', re.I)
# A count and its review state can occur in either order. Match the state
# as a unit so that the last verb of a tally cannot become a business action.
TALLY_STATE = re.compile(
    r'(?:已(?:经)?|尚?未|有?待)(?:审阅|审查|阅读|核查|检查|核对|复核|审|阅|读|查)(?=\s*(?:了?\s*\d|完(?:毕)?$|$))|'
    r'\b(?:unreviewed|unchecked|unread|outstanding|pending|remaining|not (?:yet )?(?:reviewed|checked))$', re.I)
REVIEW_SUMMARY = re.compile(
    r'(?:完整|全面|全量)?(?:审阅|阅读|核查|审查)(?:工作)?(?:尚未|未|还未|有待|待)(?:开始|完成|补充)|'
    r'(?:this is a )?(?:sample|sampling|partial) review(?: only)?|(?:the )?rest (?:are |is |remain )?(?:pending|unreviewed)', re.I)
# Only a complete scope or completeness disclaimer counts as a follow-up.
# An action conditioned on that state ("清单不完整时拒绝发布") remains prose.
FOLLOW_UP = re.compile(
    r'(?:功能点?清单|功能细节|说明)?(?:可能|或许)?(?:仍然?|尚)?'
    r'(?:不完整|(?:存在|有)遗漏|待(?:进一步)?(?:分析|核实|补充)(?:具体行为)?)')
REVIEWED_OBJECT = re.compile(r'(?:筛选|统计|列出|过滤)已审阅的?文件|\b(?:lists?|filters?|counts?) reviewed files?\b', re.I)
EN_REVIEW_TERMS = re.compile(
    r'\b(?:review(?:ed)?|sampled?|sampling|checked|read|full|all|partial|only|remaining|left|pending|in progress|'
    r'(?:in)?completed?|source|files?|module|code|not|yet|has|have|been|are|is|was|were|'
    r'(?:out )?of|the|a|so far|coverage|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
    r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b', re.I)
OBJECT_ACTION = r'(?:检查|覆盖|查看|分析|核对)'
OBJECT_JOIN = r'(?:以及|和|与|及|或|、)'
DEPENDENCY_VERB = (r'(?:调用|通过|使用|借助|访问|委托|读取|写入|查询|发送|获取|'
                   r'\b(?:calls?|uses?|invokes?|accesses|reads?|writes?|fetch(?:es)?|sends?)\b)')
CODE_OPERAND = re.compile(rf'(?:{OBJECT_ACTION}|{OBJECT_JOIN}|{DEPENDENCY_VERB})[ \t*_]*(?=`)', re.I)
SOURCE_OPERAND = '\ufffb'  # Preserve file identity until the surrounding clause is known.
BUSINESS_ACTION = re.compile(rf'(?:仅|只)?{OBJECT_ACTION}\s*\ufffc(?:\s*{OBJECT_JOIN}\s*\ufffc)*'
                             r'(?:\s*的?(?:文件|状态|源码|代码))?')
REVIEW_TERM = re.compile(
    r'(?P<review>抽样|抽查|阅读|审阅|审查|审核|复核|完成[度率]?|补[充齐全]?|核实|完善|待确认|待审[阅查]?|覆盖率)|'
    r'(?P<action>查看|看|读|检查|核对|覆盖|分析|梳理|验证)|'
    r'(?P<progress>本次|此次|这次|目前|其[他它]|其余|剩[余下]|余下|后续|之后|稍后|继续|还剩|还需|尚需|尚有|待处理|'
    r'仅|只|仍[有缺]?|尚|暂|已经?|未能?|待|正在|过|完毕|进度)|'
    r'(?P<scope>全量|少?部分|完整性?|完全|整个|整体|全面|全部|所有|少量|若干|几|全?模块|源文件|源码|源?代码|实现|'
    r'细节|详情|详细|深入|深度|细致|详尽|内容|说明|'
    r'(?:主要?|关键|核心)?(?:业务|异常|边界|失败)?(?:入口|目录|配置|规则|测试(?:用例)?|流程|路径|分支|链路|逻辑|场景|功能点?(?:清单)?))|'
    r'当前|均|工作|再|做|作|进行|通过|了|中|的|本|核心|占比?|约|总数|数|文件|状态|范围|为|个|共计?|合计|总计|[\s/／]+')
# Link words and particles can surround or separate the review and its scope.
# Other unmatched text (e.g. the object in “抽样审阅订单”) remains substantive.
REVIEW_GLUE = re.compile(rf'(?:针对|对于|对|将|把|该|此|这|相关|初步|逐一|逐步|逐|结束|还|并|也|{OBJECT_JOIN}|[\W_])+')
NAV_PROMPT = re.compile(r'参见|详见|见|参考|查阅|参阅|请阅读|点击|查看|请跳转到?|\b(?:see|refer to|click)\b', re.I)
NAV_TARGET = re.compile(
    r'更多信息|这里|此处|详情页?|详细|具体|另|请|可|的|相关|对应|以下|上述|上文|下文|上方|下方|上面|下面|章节|小节|部分|中的|'
    r'审阅(?:状态|进度|范围)|功能点?(?:清单)?|能力|入口|测试|验证|实现|源码(?:统计)?|代码|示例|说明|描述|介绍|文档|链接|位置|流程|调用|'
    r'\b(?:please|also|here|more|information|above|below|the|following|for|features?|descriptions?|sections?|'
    r'details?|entrypoints?|tests?|examples?|docs?)\b', re.I)
NAV_CONNECTOR = re.compile(r'已确认|以及|和|及其?|与|或|\b(?:and|or)\b', re.I)
REVIEW_NOTE = re.compile(
    r'(?:(?:见|参见|详见|参考)?(?:源码(?:证据)?|证据|来源|实现位置)|'
    r'\d+\s+(?:of|/)\s+\d+\s+(?:source )?files?|'
    r'(?:已完成|共计?|合计|总计|剩余|其余|还剩)?\s*\d+\s*(?:[/／]\s*\d+)?\s*个?\s*(?:源?文件|源码)?|'
    r'已登记完整审阅范围|仍须运行交付校验|'
    r'(?:only )?(?:reviewed|sampled|read|checked)\s+(?:all|\d+(?:\s*(?:/|of)\s*\d+)?)\s+(?:source )?files?|'
    r'(?:all )?(?:source )?files? (?:have been |are )?(?:reviewed|checked|read)|'
    r'(?:(?:sampled|partial|complete|incomplete)(?: review)?(?: only)?|'
    r'(?:(?:module|code) )?review (?:is )?(?:incomplete|complete|completed|pending|in progress)|'
    r'pending(?: review)?|(?:not (?:yet )?)?reviewed|evidence|source(?: code)?|todo|unknown|n/a|na))', re.I)

# Titles are aliases, not a prescribed document outline. Custom headings can
# declare their purpose with an agentsmd:section marker inside the section.
SECTIONS = {
    'purpose': ('项目定位', '项目概览', '项目简介', '概述', 'overview', 'purpose'),
    'architecture': ('架构与数据流', '架构', '数据流', 'architecture', 'data flow'),
    'commands': ('构建/运行/测试', '构建与运行', '构建与测试', '运行指南', 'commands', 'build and test', 'getting started'),
    'responsibility': ('职责与目录', '职责', '模块职责', '模块概述', 'responsibilities', 'module overview'),
    'behavior': ('功能点清单', '主要功能', '核心行为', '功能与流程', 'features', 'behavior', 'capabilities'),
    'collaboration': ('依赖与协作', '依赖', '模块协作', 'dependencies', 'collaboration'),
    'tests': ('测试与验证', '测试', '验证', 'tests', 'testing', 'validation'),
}
SECTION_TITLES = frozenset(title for aliases in SECTIONS.values() for title in aliases)


REVIEW_COLUMN = re.compile(r'(?:(?:审阅|阅读|核对)(?:状态|进度|范围|文件数)|(?:源码|文件|符号|代码行|测试)(?:统计|数量|数)|'
                           r'进度|统计|覆盖率|review (?:status|scope|progress)|progress|count)', re.I)


STATUS_COLUMN = re.compile(r'状态|status', re.I)
EMPHASIS = re.compile(r'[*_]+|~~')
METRIC = re.compile(r'[\d\s.,%％+:/／\-]+(?:个|行|项|个?(?:源?文件|符号|测试)|files?|symbols?|lines?|tests?)?', re.I)
EMPTY_DESCRIPTION = re.compile(r'(?:暂?无|尚无)(?:说明|描述|内容)?|不适用|待填写|待补充|未确认|待核实具体行为|none|tbd', re.I)
UNCERTAIN_LABEL = re.compile(r'(待核实|未确认|推断|推测|unknown|unconfirmed|inferred)[ \t]*[:：]', re.I)


def uncertainty_label(visible):
    """Recognize an explicit status field, never a word inside business prose."""
    for line in visible_text(visible).splitlines():
        line = re.sub(r'^[ \t>]*(?:[-+*]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]*)?', '', line)
        line = EMPHASIS.sub('', line.lstrip(' \t>#'))
        if match := UNCERTAIN_LABEL.match(line.lstrip()):
            return match[1]
    return None


# Match just the start. A comma inside a generic type, dictionary or string
# must not split parameters, and a return annotation ends before real prose.
CALL_START = re.compile(r'(?m)(?:(?<!\w)[A-Za-z_$][\w$.:-]*[*_~]*|^)[ \t]*(?P<opening>[(\[<])', re.ASCII)
IDENT = r'[A-Za-z_$][A-Za-z0-9_$]*'
TYPE_ATOM = re.compile(rf'(?:\.\.\.)?(?:\*+)?{IDENT}(?:\.{IDENT})*')
QUOTED_TYPE = re.compile(r'''(?P<quote>["'])(?:\\.|(?!(?P=quote))[^\\\r\n])+(?P=quote)''')
PARAM_NAME = re.compile(rf'(?:\*{{1,2}}|\.\.\.)?{IDENT}\??')
BINDING = re.compile(rf'(?:\.\.\.)?{IDENT}(?:\s*:\s*{IDENT})?(?:\s*=\s*.+)?')
JAVA_THROWS = re.compile(rf'[ \t]+throws[ \t]+{IDENT}(?:\.{IDENT})*(?:[ \t]*,[ \t]*{IDENT}(?:\.{IDENT})*)*')
HORIZONTAL_SPACE = re.compile(r'[ \t]*')
SIMPLE_TYPES = re.compile(r'(?:u?int(?:8|16|32|64)?|float(?:32|64)?|complex(?:64|128)|bool|byte|rune|'
                          r'error|any|string|number|boolean|str|bytes|void|double|long|char|short|object|None|'
                          r'comparable|uintptr)')
CHANNEL = re.compile(r'(?:<-\s*chan\b|chan\s*<-|chan\b)\s*')
PAIRS = {'(': ')', '[': ']', '<': '>', '{': '}'}
TYPE_OPERATOR = re.compile(r'[ \t]*(?:\\?[|&]|=>)[ \t]*')
EXCEPTION_NOTE = re.compile(r'(?:throws?|raises?|returns?|on|if|when)\s+', re.I)
DECLARATION = re.compile(r'(?:(?:async|export|default)\s+)*(?:func|def|function)\s+|'
                         r'(?:(?:public|private|protected|static|final|abstract)\s+)+[\w.]+\s+|'
                         r'(?:String|void|int|long|boolean|double|float)\s+')


def scan_group(text, start):
    """Return the end and top-level fields of a balanced group, or None."""
    stack, fields, quote = [PAIRS[text[start]]], [], None
    field = i = start + 1
    while i < len(text):
        c = text[i]
        if c == '\\':
            i += 2
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == '<' and i + 1 < len(text) and text[i + 1] == '-':
            i += 1  # Go channel direction, not a generic-type delimiter.
        elif c in PAIRS:
            stack.append(PAIRS[c])
        elif c == '>' and text[i - 1] in '=-':
            pass  # Arrow type inside an annotation.
        elif c in PAIRS.values():
            if stack.pop() != c:
                return None
            if not stack:
                if text[field:i].strip():
                    fields.append(text[field:i].strip())
                return i + 1, fields
        elif c == ',' and len(stack) == 1:
            fields.append(text[field:i].strip())
            field = i + 1
        i += 1
    return None


def type_end(text, start=0, *, annotated=False):
    """Scan one type, requiring type-like spelling for an unmarked return."""
    pos = start
    while pos < len(text):
        if channel := CHANNEL.match(text, pos):
            pos = channel.end()
            annotated = True
            continue
        atom = TYPE_ATOM.match(text, pos)
        if annotated and (quoted := QUOTED_TYPE.match(text, pos)):
            pos = quoted.end()
        elif atom:
            name = atom[0]
            pos = atom.end()
            if not (annotated or name[0].isupper() or SIMPLE_TYPES.fullmatch(name)
                    or '.' in name or '*' in name or name in ('map', 'func', 'interface', 'struct')):
                return None
        elif text[pos] not in '([{':
            return None
        # A Go function type has its own argument group and optional result.
        # Consume that result before testing the enclosing parameter boundary.
        if atom and atom[0] == 'func' and text.startswith('(', pos):
            args = scan_group(text, pos)
            if not args:
                return None
            pos = args[0]
            result = HORIZONTAL_SPACE.match(text, pos).end()
            if text.startswith('(', result):
                group = scan_group(text, result)
                return group[0] if group else None
            if result < len(text) and not BEHAVIOR.match(text, result):
                pos = result
                annotated = True
                continue
            return pos
        while pos < len(text) and text[pos] in PAIRS:
            if pos != start and text[pos] == '(' and not (atom and atom[0] == 'func'):
                break  # A note after a type such as "int(负值抛出异常)" is prose.
            group = scan_group(text, pos)
            if group is None:
                return None
            pos = group[0]
        # Go slices, maps and pointer types can precede another type.
        if pos > start and text[pos - 1] == ']' and TYPE_ATOM.match(text, pos):
            annotated = True
            continue
        operator = TYPE_OPERATOR.match(text, pos)
        if not operator:
            return pos
        pos = operator.end()
        annotated = True
    return None


def java_parameter(field):
    """Java varargs place the ellipsis after the type and before the name."""
    parts = field.removeprefix('final ').rsplit(None, 1)
    if len(parts) != 2 or not re.fullmatch(IDENT, parts[1]):
        return False
    typ = parts[0].removesuffix('...').rstrip()
    return bool(typ) and type_end(typ) == len(typ)


def binding(field):
    """Follow only nested JS object/array bindings, never free text in braces."""
    pending = [field]
    while pending:
        item = pending.pop()
        if BINDING.fullmatch(item):
            continue
        key, colon, target = item.partition(':')
        target = target.strip()
        if not colon or not target.startswith(('{', '[')) or not re.fullmatch(IDENT, key.strip()):
            return False
        group = scan_group(target, 0)
        if not group or group[0] != len(target):
            return False
        pending.extend(group[1])
    return True


def parameter(field):
    """Recognize untyped, annotated, Go name/type and Java type/name forms."""
    if field in ('*', '/'):
        return True
    if EXCEPTION_NOTE.match(field):
        return False
    if field.startswith(('{', '[')):
        # JS/TS destructuring binds several names to a single annotated
        # parameter. Do not consume arbitrary notes in braces or brackets.
        group = scan_group(field, 0)
        if not group or not all(binding(item) for item in group[1]):
            return False
        suffix = field[group[0]:].strip()
        if not suffix or suffix.startswith('='):
            return True
        if not suffix.startswith(':'):
            return False
        value = suffix[1:].strip()
        end = type_end(value, annotated=True)
        return end is not None and (end == len(value) or value[end:].lstrip().startswith('='))
    declaration = re.split(r'(?<![=])=(?!>)', field, maxsplit=1)[0].strip()
    name, colon, annotation = declaration.partition(':')
    if PARAM_NAME.fullmatch(name.strip()):
        value = annotation.strip()
        return not colon or type_end(value, annotated=True) == len(value)
    parts = declaration.split(None, 1)
    if len(parts) != 2:
        return False
    first, rest = parts
    if PARAM_NAME.fullmatch(first) and type_end(rest) == len(rest):
        return True
    return java_parameter(declaration)


RETURN_PREFIX = re.compile(r'[ \t]*(?:(->|:)[ \t]*)?')


def signature_end(text, start):
    """Only consume a following parenthesis if it holds a Go return list."""
    prefix = RETURN_PREFIX.match(text, start)
    pos = prefix.end()
    if text.startswith('(', pos):
        group = scan_group(text, pos)
        if group and group[1] and all(not BEHAVIOR.search(t) and
                (type_end(t) == len(t) or (' ' in t and parameter(t))) for t in group[1]):
            return group[0]
        return start
    if BEHAVIOR.match(text, pos):
        return start
    if not prefix[1] and text.startswith(('[', '{'), pos):
        # A plain bracketed note is not a return type. A Go array/slice
        # requires an element type immediately after the closing bracket.
        group = scan_group(text, pos)
        if not group or not text.startswith('[', pos) or not TYPE_ATOM.match(text, group[0]):
            return start
    return type_end(text, pos, annotated=bool(prefix[1])) or start


def go_type_parameters(fields):
    """Go permits shared constraints and unions such as [K, V ~int | ~string]."""
    for field in fields:
        parts = field.split(None, 1)
        if not parts or not re.fullmatch(IDENT, parts[0]):
            return False
        if len(parts) == 2:
            constraint = parts[1].replace('~', '')
            if not constraint or type_end(constraint, annotated=True) != len(constraint):
                return False
    return bool(fields and len(fields[-1].split(None, 1)) == 2)


def without_signatures(text):
    """Skip only well-formed signatures, keeping trailing behavior or exceptions."""
    cursor, parts = 0, []
    for match in CALL_START.finditer(text):
        if match.start() < cursor:
            continue
        if match[0][:-1].endswith((' ', '\t')) and BEHAVIOR.match(text, match.start()):
            continue  # "returns (value)" is prose, whereas "save(value)" is a signature.
        opening = match.start('opening')
        if match['opening'] in '[<':
            # The capability label may already have been removed. Require
            # typed Go parameters and a following argument list, not a note.
            generics = scan_group(text, opening)
            if not generics or not generics[1]:
                continue
            if match['opening'] == '[' and not go_type_parameters(generics[1]):
                continue
            if match['opening'] == '<' and not all(
                    re.fullmatch(rf'{IDENT}(?:\s+extends\s+.+)?', t) for t in generics[1]):
                continue
            opening = generics[0]
            if not text.startswith('(', opening):
                continue
        group = scan_group(text, opening)
        if group is None or not all(parameter(arg) for arg in group[1]):
            continue
        before = text[cursor:match.start()]
        if not DECLARATION.fullmatch(before.lstrip()):
            parts.append(before)
        cursor = signature_end(text, group[0])
        # Only a Java declaration with a typed parameter establishes a
        # throws clause. Keep "run(value) throws ..." as exception prose.
        if cursor == group[0] and (throws := JAVA_THROWS.match(text, cursor)):
            if any(java_parameter(arg) for arg in group[1]):
                cursor = throws.end()
    parts.append(text[cursor:])
    return ' '.join(parts)


def navigation_only(phrase, continuing=False):
    """After removing links, distinguish directions to sections from an explanation."""
    if phrase.casefold() in SECTION_TITLES or phrase in ('入口', '入口链接', '详情', '链接', '说明'):
        return True
    remainder = NAV_CONNECTOR.sub(' ', phrase)
    if continuing or NAV_PROMPT.search(remainder):
        remainder = NAV_TARGET.sub(' ', NAV_PROMPT.sub(' ', remainder))
    return not re.search(r'\w', remainder)


def with_measurements(visible, source, code):
    """Restore only visible numeric literals, preserving the shared Markdown offsets."""
    result = list(visible)
    for a, b in code.values():
        value = source[a:b].strip()
        if re.fullmatch(r'\d+(?:\.\d+)?', value) or PROPORTION.fullmatch(value):
            result[a:b] = source[a:b]
    return ''.join(result)


def progress_clause(phrase, reviewing):
    """Strong progress signals classify the whole clause, including modifiers."""
    action = REVIEW_CONTEXT.search(phrase)
    pending = REVIEW_STATE.search(phrase)
    scoped = REVIEW_SCOPE.search(phrase)
    measured = '%' in phrase
    if REVIEW_SUMMARY.fullmatch(phrase):
        return True
    if reviewing and FOLLOW_UP.fullmatch(phrase):
        return True
    if REVIEWED_OBJECT.search(phrase) and not (pending or measured):
        return False
    if TALLY_STATE.search(phrase) and REVIEW_MEASURE.search(phrase):
        return True
    # "13 个文件未审" is a tally regardless of the words before the count.
    # A business action like "清理剩余文件" has no trailing audit operation.
    if pending and REVIEW_WORK.search(phrase) and (reviewing or scoped or REVIEW_MEASURE.search(phrase)):
        return True
    if action and re.search(r'\b(?:sample|partially)\b', phrase, re.I) and REVIEW_RESULT.search(phrase):
        return True
    if pending and (action or REVIEW_LEAD.match(phrase)) and (scoped or (reviewing and REVIEW_MEASURE.search(phrase))):
        return True
    if action and (scoped or measured or action.end() == len(phrase)) and (pending or REVIEW_RESULT.search(phrase)):
        return True
    return False


def check_operation(phrase, reviewing=False):
    """Require a report marker, review tally or source scope to override a check."""
    check = CHECK_OPERATION.search(phrase)
    if not check or CHECK_REPORT.search(phrase[:check.start()]):
        return False
    target = phrase[check.end():].strip().removeprefix('过').lstrip()
    # A restricted tally is still progress, including inline numeric literals.
    restricted = phrase.startswith(('仅', '只')) or (check.start() == 0 and (reviewing or '%' in target))
    if restricted and REVIEW_MEASURE.fullmatch(target):
        return False
    return (bool(target) and not target.startswith(('了', '完毕')) and not CHECK_SCOPE.fullmatch(target)
            and not REVIEW_ACTIVITY.search(target))


def gap_result(phrase, *, listed=False):
    """Distinguish a condition on coverage from an action inside the excluded object."""
    # An explicit colon list is handled at sentence level. For an ordinary
    # condition, recognize its structure without prescribing the following verb.
    predicate = (GAP_GUARD if listed else BEHAVIOR).search(phrase)
    if not predicate and not listed:
        predicate = CLAUSE_LEAD.search(phrase)
    if not predicate:
        return False
    # “失败时返回错误的分支” names an excluded branch. A possessive in
    # a real outcome such as “返回用户的默认值” is not a scope marker.
    _, modifier, noun = phrase[predicate.end():].rpartition('的')
    term = REVIEW_TERM.match(noun) if modifier else None
    return not (term and term.lastgroup == 'scope')


def review_note(phrase, reviewing=False):
    """Classify complete progress reports, then terse labels and standalone counts."""
    phrase = PROPORTION.sub('%', phrase)
    if REVIEW_NOTE.fullmatch(phrase.replace('%', '').strip()) or fixed_scope(phrase, reviewing):
        return True
    if GAP_LABEL.fullmatch(phrase):
        return True
    if gap := REVIEW_GAP.match(phrase):
        subject = phrase[gap.end():]
        # “未覆盖的配置项…” can introduce the subject of an independent
        # business sentence even when the preceding sentence discussed review.
        listed = '、' in subject
        if listed or GAP_SUBJECT.search(subject) or (reviewing and not subject.startswith('的')):
            return not gap_result(phrase, listed=listed)
    if BEHAVIOR.search(phrase) or check_operation(phrase, reviewing):
        return False
    if progress_clause(phrase, reviewing):
        return True
    remaining, count = REVIEW_MEASURE.subn(' ', phrase)
    remaining = remaining.strip()
    if REVIEW_COLUMN.fullmatch(remaining) or STATUS_COLUMN.fullmatch(remaining):
        return True
    if reviewing and (count or REVIEW_CONTEXT.search(remaining)) and not EN_REVIEW_TERMS.sub('', remaining).strip():
        return True
    position, terms = 0, set()
    for term in REVIEW_TERM.finditer(remaining):
        if term.start() > position and not REVIEW_GLUE.fullmatch(remaining[position:term.start()]):
            return False
        terms.add(term.lastgroup)
        position = term.end()
    if position < len(remaining) and not REVIEW_GLUE.fullmatch(remaining[position:]):
        return False
    # An adjacent label can identify a scope or tally as review metadata.
    # A number of files can also be an input to an actual operation.
    return ('review' in terms or (reviewing and (count > 0 or bool(terms & {'scope', 'progress'})))
            or ('action' in terms and ('progress' in terms or '%' in phrase)))


REVIEW_FIELD = re.compile(r'(?:审阅|审查|阅读|复核)(?:状态|范围|进度)?|review(?: (?:status|scope|progress))?', re.I)
SAMPLED_LABEL = re.compile(r'(?:本次|目前|仅|只|已)*抽样(?:说明)?|sampled(?: only)?', re.I)
SAMPLED_HINT = re.compile(r'抽样|未完成|部分|\b(?:sampled|sampl(?:e|ing) review|partial(?:ly)?|incomplete)\b', re.I)
OUTSTANDING_REVIEW = re.compile(
    r'源?文件\s*(?:尚?未|待)(?:审阅?|阅读|复核)$|'
    r'\bfiles?\s+(?:unreviewed|not (?:yet )?reviewed)$', re.I)
UNREVIEWED_NOTICE = re.compile(
    r'(?:尚|暂|还)?(?:未|待)(?:完成)?(?:实现|源码|代码)?(?:审阅|阅读|审查|复核)(?:整个模块)?|'
    r'unreviewed|pending review|not (?:yet )?reviewed', re.I)
COMPLETE_NOTICE = re.compile(
    r'(?:已登记|已完成|已)?(?:完整|全量|全面)(?:审阅|阅读|审查|复核)(?:范围)?|'
    r'(?:审阅|阅读|审查|复核)已?完成|(?:full|completed?) review|(?:code )?review (?:is )?completed?', re.I)
COMPLETE_VALUE = re.compile(r'完整|全量|全部|已?完成|completed?|full', re.I)


def review_text(text):
    """Normalize formatting without losing the numerator or denominator of a tally."""
    text = EMPHASIS.sub('', text)
    return re.sub(r'(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])', '', text)


def introduces_exclusions(text):
    return bool(GAP_LIST_LEAD.search(review_text(visible_text(text))))


def fixed_scope(phrase, labeled):
    """Recognize explicit states before interpreting partial-review hints."""
    if UNREVIEWED_NOTICE.fullmatch(phrase):
        return 'unreviewed'
    if COMPLETE_NOTICE.fullmatch(phrase) or (labeled and COMPLETE_VALUE.fullmatch(phrase)):
        return 'complete'
    return None


def measured_scopes(phrase):
    """Classify completed work, keeping a zero backlog distinct from zero progress."""
    for match in PROPORTION.finditer(phrase):
        done, total = float(match['part']), float(match['total'] or 100)
        if not total or done > total:
            continue
        if done == 0:
            yield 'unreviewed'
        elif done == total:
            yield 'complete'
        else:
            yield 'sampled'


def notice_progress(phrase, labeled):
    """Only a review field or a review action gives a measurement its meaning."""
    outstanding = OUTSTANDING_REVIEW.search(phrase)
    if not (labeled or outstanding or REVIEW_ACTIVITY.search(phrase)):
        return
    if not review_note(phrase, reviewing=True):
        return
    measured = REVIEW_MEASURE.search(phrase)
    if outstanding:
        # “其他文件尚未审阅” and a positive backlog both imply partial
        # review. A zero backlog is not a declaration of zero progress.
        if not measured or measured['amount'].strip('0'):
            yield 'sampled'
        return
    if scopes := tuple(measured_scopes(phrase)):
        yield from scopes
        return
    file_count = measured and REVIEW_SCOPE.search(phrase)
    if file_count and not measured['amount'].strip('0'):
        yield 'unreviewed'
    elif SAMPLED_HINT.search(phrase) or (file_count and re.search(r'仅|只|\bonly\b', phrase, re.I)):
        yield 'sampled'


def notice_scopes(text, *, review_field=False, standalone=True):
    """Collect all visible declarations, even if the same line contradicts itself."""
    text = review_text(visible_text(text)).strip(' \t\r#>~+-.。；;')
    if standalone and SAMPLED_LABEL.fullmatch(text):
        yield 'sampled'
        return
    for sentence in re.split(r'[。；;！？!?]|\.(?=\s|$)', text):
        fields = re.split(r'[:：]', sentence, maxsplit=1)
        # "Partial review: 2 of 15 files" declares the scope on the left.
        # Only a review label can lend context to a short value on the right.
        labeled = review_field and len(fields) == 1
        for field in fields:
            for phrase in re.split(r'[，,()（）]', field):
                phrase = phrase.strip()
                if not phrase or NAV_PROMPT.search(phrase):
                    continue
                if scope := fixed_scope(phrase, labeled):
                    yield scope
                else:
                    yield from notice_progress(phrase, labeled)
            labeled = bool(REVIEW_FIELD.fullmatch(field.strip()))


def sampled_notice(text, *, review_field=False, standalone=True):
    return 'sampled' in notice_scopes(text, review_field=review_field, standalone=standalone)


def review_scopes(prose, *, tables=None, span=None, stats_columns=None):
    """Read a document or managed region with the original table coordinates."""
    if tables is None:
        tables = {b.start: b.table for b in document_blocks(prose) if b.table}
    offset, end = span or (0, len(prose))
    review_columns = set()
    review_heading = in_stats = False
    for raw in prose[offset:end].splitlines(keepends=True):
        layout = tables.get(offset)
        offset += len(raw)
        if not layout:
            if not raw.strip():
                continue
            yield from notice_scopes(raw.rstrip('\r\n'), review_field=review_heading)
            label = review_text(visible_text(raw)).strip(' \t\r\n#>~+-:：')
            review_heading = bool(REVIEW_FIELD.fullmatch(label))
            continue
        review_heading = False
        cells = [raw[a:b] for a, b in layout.cells]
        if layout.kind == 'header':
            labels = tuple(review_text(visible_text(cell)).strip() for cell in cells)
            in_stats = labels == stats_columns
            review_columns = {i for i, label in enumerate(labels) if REVIEW_FIELD.fullmatch(label)}
        elif layout.kind == 'body' and not in_stats:
            for i, cell in enumerate(cells):
                yield from notice_scopes(cell, review_field=i in review_columns, standalone=False)


def has_sampled_status(prose, *, tables=None):
    return 'sampled' in review_scopes(prose, tables=tables)


def prose_clauses(row, reviewing):
    """Yield independent phrases and sentence boundaries, preserving review context."""
    parent_review = enumerating = after_colon = False
    gap_label = explicit_list = review_sentence = False
    depth = 0
    parts = re.split(r'([()（）:：，,。;；！？!?\n]|\.(?![a-zA-Z0-9_]))', row)
    for index, part in enumerate(parts):
        # Punctuation inside a scope example belongs to the example. A
        # predicate following its closing parenthesis remains independent.
        if depth:
            if part in ('(', '（'):
                depth += 1
            elif part in (')', '）'):
                depth -= 1
            continue
        if part in ('(', '（'):
            if parent_review:
                depth = 1
            continue
        # The period in an item number belongs to the exclusion list.
        if explicit_list and part == '.' and re.search(r'(?:^|[\s、])\d+$', parts[index - 1]):
            continue
        if len(part) == 1 and part in '。.；;！？!?':
            parent_review = enumerating = after_colon = False
            gap_label = explicit_list = review_sentence = False
            yield None
            continue
        # A labeled exclusion enumerates objects through the sentence end,
        # including verb phrases and comma-separated failure conditions.
        if explicit_list:
            continue
        if part in (':', '：'):
            explicit_list = gap_label
            after_colon = enumerating = parent_review
            continue
        if part in (',', '，', ')', '）'):
            parent_review = enumerating
            gap_label = after_colon = False
            continue
        phrase = part.strip(' \t\r\n#*>_`~+[]-').strip()
        if not phrase:
            continue
        if SOURCE_OPERAND in phrase:
            phrase = phrase.replace(SOURCE_OPERAND, '\ufffc')
            if review_sentence and BUSINESS_ACTION.fullmatch(phrase):
                continue
        # A colon or a gap can govern several comma-separated objects.
        # Recognize new predicates without enumerating domain nouns.
        if enumerating:
            # A review label governs the first object after the colon.
            if after_colon:
                after_colon = False
                if not gap_result(phrase, listed=True):
                    continue
            elif not (CLAUSE_LEAD.search(phrase) or BEHAVIOR.search(phrase) or check_operation(phrase, reviewing)
                      or re.match(DEPENDENCY_VERB, phrase, re.I)):
                continue
        gap_label = bool(GAP_LABEL.fullmatch(phrase))
        metadata = review_note(phrase, reviewing)
        if metadata and REVIEW_CONTEXT.search(phrase):
            review_sentence = True
        # An explicit gap introduces its own review context even when the
        # author omitted the introductory “已抽样审阅” clause.
        enumerating = metadata and bool(REVIEW_GAP.match(phrase))
        parent_review = enumerating or (reviewing and metadata)
        if not metadata or BUSINESS_ACTION.fullmatch(phrase):
            yield phrase


def explains_row(row, names=None):
    """Recognize authored text beyond citations, markup, counts and review status."""
    row = re.sub(r'(?m)^[ \t>]*(?:[-+*]|\d+[.)])\s+(?:\[[ xX]\]\s*)?', '', row)
    row = without_signatures(mask_urls(visible_text(row)))
    if names:
        row = names.unwrap_entry(row.lstrip(' \t>'))
        row = names.pattern.sub(' ', row)
    # Strip formatting only after binding literal IDs such as _run and __init__.
    # Normalize both forms before punctuation splitting so a decimal point
    # cannot split one measurement into two unrelated fragments.
    row = PROPORTION.sub('%', review_text(row))
    reviewing = bool(REVIEW_CONTEXT.search(row))
    # Carry a navigation prompt across enumerated targets, but never into
    # an earlier action or a new sentence.
    navigating = False
    for phrase in prose_clauses(row, reviewing):
        if phrase is None:
            navigating = False
            continue
        if EMPTY_DESCRIPTION.fullmatch(phrase):
            continue
        # A named code operand distinguishes a real action from an
        # otherwise bare navigation prompt such as “查看[详情]”.
        if BUSINESS_ACTION.fullmatch(phrase):
            return True
        if navigation_only(phrase, navigating):
            navigating = navigating or bool(NAV_PROMPT.search(phrase))
            continue
        navigating = False
        if re.search(r'[^\W\d_]', phrase) and not METRIC.fullmatch(phrase):
            return True
    return False
