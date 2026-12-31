"""Extract aligned descriptions, capability identities and links from Markdown."""
from bisect import bisect_left
from dataclasses import dataclass
from functools import cached_property
from pathlib import PurePosixPath
import re
from urllib.parse import unquote

from explanation import (CODE_OPERAND, DEPENDENCY_VERB, EMPHASIS, METRIC, PAIRS, SOURCE_OPERAND,
                         REVIEW_COLUMN, STATUS_COLUMN, explains_row, introduces_exclusions, scan_group,
                         signature_end, with_measurements)
from markdownlinks import (LIST_ITEM, MARKUP, THEMATIC_BREAK, Heading, Link, TableRow,
                           blank, document_blocks, document_links, escaped, mask_urls, parse_document,
                           prose_mask, visible_status, visible_text)
from scanpolicy import SOURCE_EXTS


COUNT_COLUMN = re.compile(r'(?:源?文件|(?:索引)?符号|代码行|测试|源码)(?:统计|数量|数)?|统计|数量|'
                          r'(?:(?:source )?(?:files?|symbols?|lines?|tests?)(?: count)?|count)', re.I)
ID_COLUMN = re.compile(r'(?:(?:功能点?|能力|capability|feature)[ _|/-]*)?id', re.I)
TITLE_WITH_ID = re.compile(r'(?P<title>[^\s()（）：:][^()（）：:，,。；;\n]*)[（(][ \t]*'
                           r'(?P<id>[\w.*~:-]+)[ \t]*[）)]', re.ASCII)
CALL_VERB = r'(?:调用|依赖|使用|委托|交给|复用|\b(?:calls?|uses?|invokes?|depends on)\b)'
DEPENDENCY_PREFIX = re.compile(rf'(?:{CALL_VERB}|访问)\s*$', re.I)
DEPENDENCY_ACTION = re.compile(rf'{DEPENDENCY_VERB}|{CALL_VERB}', re.I)
CALL_TARGET = re.compile(rf'{CALL_VERB}|由', re.I)
FEATURE_COLUMN = re.compile(r'(?:能力|功能点?)(?:名称|标题)?|(?:capability|feature)(?:[ _-]+(?:name|title))?', re.I)
NAME_COLUMN = re.compile(rf'{FEATURE_COLUMN.pattern}|名称|标题|标识|name|title', re.I)
DEPENDENCY_LABEL = re.compile(r'(?:内部|外部|主要|关键|上游|下游)?依赖|(?:external |internal )?\bdependenc(?:y|ies)\b', re.I)
DEPENDENCY_RELATION = re.compile(rf'{DEPENDENCY_VERB}|向|从|将', re.I)
DEPENDENCY_EFFECT = re.compile(
    r'(?:校验|验证|检查|处理|计算|转换|读取|获取|查询|发送|写入|保存|提交|返回|抛出|执行|生成|更新|记录|加载|'
    r'用于|以便|然后|再|并)\s*[\w\ufffc]|\b(?:from|to|for|then|and|with)\s+[\w\ufffc]', re.I)
CATEGORY_COLUMN = re.compile(r'(?:源码)?类别(?:[（(].*[）)])?|分类|语言|类型|模块|分组|'
                             r'category|language|type|module|group', re.I)
METADATA_COLUMN = re.compile(r'负责人|维护人|责任人|作者|审[阅核](?:状态|备注)|实现位置|关键实现|入口位置|源码位置|'
                             r'^(?:测试(?:文件|用例|状态)|(?:输入|输出|返回值)类型)$|'
                             r'^(?:入口|实现|符号|证据|链接|位置|路径|版本|日期)$|'
                             r'\b(?:owner|author|maintainer|entrypoint|implementation|location|links?|evidence)\b', re.I)
EXPLANATION_COLUMN = re.compile(
    r'职责|说明|描述|行为|规则|逻辑|流程|处理|操作|输入|输出|触发|结果|作用|用途|协作|测试|验证|命令|原因|备注|'
    r'异常|副作用|边界条件|失败条件|前置条件|返回值|'
    r'\b(?:responsibilities|responsibility|description|explanation|purpose|behaviou?r|rules?|logic|flow|processing|'
    r'inputs?|outputs?|triggers?|results?|effects?|tests?|validation|commands?|reasons?|notes?|'
    r'actions?|operations?|exceptions?|errors?|preconditions?|returns?)\b', re.I)
ANCHOR_TOKEN = re.compile(r'\x00\d+\x00')
EMPHASIZED_ANCHOR = re.compile(rf'(?<!\\)(\*{{1,3}}|_{{1,3}}|~~)({ANCHOR_TOKEN.pattern}.*?)(?<!\\)\1', re.S)


@dataclass(frozen=True)
class FeatureEntry:
    """An authored entry and its owning list items, in original document offsets."""
    offset: int
    capability_id: str | None
    display_name: str
    description: str
    links: frozenset[str]
    containers: tuple[int, ...]


@dataclass(frozen=True)
class RenderedTableRow(TableRow):
    # Preserve which IDs were explicitly marked before prose masking erased
    # link and code delimiters. A plain display name can start with an ID too.
    marked_ids: tuple[str | None, ...] = ()
    dependency_section: bool = False


@dataclass(frozen=True)
class TableSchema:
    headers: tuple[str, ...]
    identity: tuple[int, ...]
    dependencies: frozenset[int]
    descriptions: frozenset[int]
    auxiliary: bool

    @classmethod
    def from_header(cls, layout, dependency_section):
        headers = tuple(label.replace(r'\|', '|').strip('*_~` \t') for label in layout.cell_text)
        identity = tuple(j for pattern in (ID_COLUMN, NAME_COLUMN)
                         for j, name in enumerate(headers) if pattern.fullmatch(name))
        dependencies = frozenset(j for j, name in enumerate(headers) if DEPENDENCY_LABEL.search(name))
        descriptions = frozenset(j for j, name in enumerate(headers)
                                 if j not in dependencies and EXPLANATION_COLUMN.search(name)
                                 and not METADATA_COLUMN.search(name) and not REVIEW_COLUMN.fullmatch(name))
        feature = any(FEATURE_COLUMN.match(headers[j]) for j in identity)
        # A category/count table stays auxiliary when it gains an explanation.
        # A generic "文件" field in an ID/description table can be a source path.
        grouped = any(CATEGORY_COLUMN.fullmatch(name) for name in headers)
        statistics = any(COUNT_COLUMN.fullmatch(name) and (
            grouped or not descriptions or re.search(r'(?:统计|数量|数|count)$', name, re.I)) for name in headers)
        if isinstance(layout, RenderedTableRow):
            dependency_section = dependency_section or layout.dependency_section
        auxiliary = not feature and (dependency_section or statistics or (bool(dependencies) and not descriptions))
        return cls(headers, identity, dependencies, descriptions, auxiliary)


@dataclass(frozen=True)
class TableIdentity:
    subject: str | None
    display_name: str
    explicit_id: str | None
    qualified_columns: tuple[int, ...]
    unresolved_feature: str | None


@dataclass(frozen=True)
class QualifiedLabel:
    title: str
    capability_id: str
    end: int


def refers_to_dependency(title, cid, names):
    # Once an exact leading ID has been followed by prose, parentheses
    # belong to that prose. A prefix of a custom display name (计算列表)
    # can still be a registered title (计算) without being an ID.
    lead = names.unwrap_entry(title)
    if first := names.pattern.match(lead):
        tail = lead[first.end():].strip()
        if not tail:
            return False
        # Two registered labels separated by prose identify the owner and
        # the referenced operation, regardless of the verb joining them.
        return (first['name'] in names.ids or bool(DEPENDENCY_ACTION.search(tail))
                or names.ends_with_alias(tail, cid, require_prefix=True))
    if DEPENDENCY_PREFIX.search(lead):
        return True
    # A registered name after a call verb is its object ("调用计算（run）").
    # A custom label like "读取列表" is still allowed.
    verb = CALL_TARGET.search(lead)
    return bool(verb and names.ends_with_alias(lead[verb.end():], cid))


def qualified_label(value, names):
    """Recognize only a leading display name and registered ID, never a call target."""
    pair = TITLE_WITH_ID.match(value)
    if not pair:
        return None
    title = pair['title'].strip()
    cid = pair['id']
    if names and cid not in names.ids:
        marked = names.pattern.fullmatch(cid)
        if not marked or marked['name'] not in names.ids:
            return None
        cid = marked['name']
    if names and refers_to_dependency(title, cid, names):
        return None
    return QualifiedLabel(title.strip('*~'), cid, pair.end())


class CapabilityNames:
    """Match one non-overlapping set of aliases, preferring IDs to shared titles."""
    def __init__(self, capabilities):
        self.ids = {cap['id'] for cap in capabilities}
        self.aliases = {}
        for cap in capabilities:
            for name in (cap['id'], cap.get('title')):
                if name:
                    self.aliases.setdefault(name.casefold(), set()).add(cap['id'])
        alternatives = '|'.join(re.escape(n) for n in sorted(self.aliases, key=len, reverse=True))
        ids = '|'.join(re.escape(n) for n in sorted(self.ids, key=len, reverse=True))
        # Punctuation inside an identifier joins its parts. A following period
        # or a colon before explanatory text is still ordinary punctuation.
        # Prefer the complete identifier (__init__, _run). Only retry with
        # paired emphasis when no literal alias fits the identifier boundaries.
        self.pattern = re.compile(
            rf'(?<![A-Za-z0-9_])(?<![A-Za-z0-9_.:-][.:-])'
            rf'(?:(?P<em>_{{1,3}}|\*{{1,3}}|~~)[ \t]*)??(?P<name>(?-i:{ids})|{alternatives})'
            rf'(?(em)[ \t]*(?:(?P<separator>[:：])[ \t]*)?(?P=em))'
            rf'(?![A-Za-z0-9_]|[.:-][A-Za-z0-9_.:-])', re.I)

    def ends_with_alias(self, text, cid, *, require_prefix=False):
        return any(m.end() == len(text) and (not require_prefix or m.start() > 0)
                   and cid in self.aliases.get(m['name'].casefold(), ())
                   for m in self.pattern.finditer(text))

    def unwrap_entry(self, text):
        """Prefer a literal ID, then peel paired emphasis around a full entry."""
        while not self.pattern.match(text):
            marker = re.match(r'(\*{1,3}|_{1,3}|~~)[ \t]*', text)
            if not marker:
                break
            close = text.rfind(marker[1], marker.end())
            if close < 0 or text[close - 1] == '\\' or (marker[1][0] == '_' and
                    re.match(r'\w', text[close + len(marker[1]):])):
                break
            text = text[marker.end():close] + text[close + len(marker[1]):]
        return text

    def starts(self, text):
        return bool(self.pattern.match(self.unwrap_entry(text)) or qualified_label(text, self))

    def subject(self, text):
        # A heading or identity cell may mention other abilities later. Only
        # its leading name can designate a new subject.
        text = self.unwrap_entry(visible_text(text).strip())
        if pair := qualified_label(text, self):
            return pair.capability_id
        match = self.pattern.match(text)
        if not match:
            return None
        return self.exact(match['name'])

    def exact(self, label):
        """Resolve a whole literal label without treating its suffix as disposable."""
        if label in self.ids:
            return label
        choices = self.aliases.get(label.casefold(), set())
        if len(choices) == 1:
            return next(iter(choices))
        return None


def compact_separator(prose, names, explicit_id):
    """Locate a display-name separator in an aligned cell with code and links masked."""
    prose = mask_urls(prose)
    start = len(prose) - len(prose.lstrip())
    match = names.pattern.match(prose, start) if names else None
    if match and match['name'] == explicit_id:
        start = match.end()
    # Keep offsets aligned with the original Markdown, including Chinese labels.
    prose = prose.replace('（', '(').replace('）', ')')
    i = start
    while i < len(prose):
        if prose[i] in PAIRS:
            group = scan_group(prose, i)
            if not group:
                return None
            i = group[0]
            # A colon after a parameter list can introduce a return type.
            if prose[i:].lstrip().startswith(':') and signature_end(prose, i) > i:
                return None
            continue
        if prose[i] in ':：' and not escaped(prose, i):
            return i
        i += 1
    return None


def feature_description(value, names, identity, marked_id):
    """A feature column may combine an identifier and its explanation."""
    if identity.explicit_id is not None and marked_id != identity.explicit_id:
        split = compact_separator(value, names, identity.explicit_id)
        if split is not None:
            return ' '.join(ANCHOR_TOKEN.findall(value[:split]) + [value[split + 1:]])
        return ' '.join(ANCHOR_TOKEN.findall(value))
    if ANCHOR_TOKEN.match(value):
        return value
    if names and names.starts(value):
        return row_label(value, names)[2]
    pair = re.split(r'[\s:：]+', value, maxsplit=1)
    return pair[1] if len(pair) == 2 else ''


def table_identity(schema, labels, names):
    """Prefer an explicit ID, then a qualified display name, then a leading alias."""
    explicit = qualified = title = None
    titles = []
    display = ''
    for j in schema.identity:
        if j >= len(labels) or not (value := labels[j]):
            continue
        if ID_COLUMN.fullmatch(schema.headers[j]):
            # Only an empty ID permits fallback to the title column.
            if explicit is None:
                explicit = value
        elif pair := qualified_label(value, names):
            # A multiword display title and its ID are one label, including
            # when the title contains emphasis, inline code or a local link.
            titles.append(j)
            if qualified is None:
                qualified = pair.capability_id
                display = pair.title
        elif title is None:
            title = value
            if not display:
                match = names.pattern.match(value) if names and explicit is None else None
                display = match['name'] if match else re.split(r'[:：]', value, maxsplit=1)[0].strip()
    if explicit is not None:
        subject = explicit if not names or explicit in names.ids else None
    else:
        subject = qualified or (names.subject(title) if names and title else title)
    # A populated feature column declares an identity. A generic name in a
    # supporting table can simply be a component, even inside a claim.
    unresolved = None
    if names and not subject and explicit is None:
        unresolved = next((labels[j] for j in schema.identity if j < len(labels) and labels[j]
                           and FEATURE_COLUMN.fullmatch(schema.headers[j])), None)
    return TableIdentity(subject, display, explicit, tuple(titles), unresolved)


def qualified_description(value):
    """Drop the matched title (ID) prefix, keeping links and only its prose suffix."""
    # Work in the masked cell, not the rendered label. Titles may include
    # markup and links with very different source and display lengths.
    close = re.search(r'[）)]', value)
    if close:
        head, tail = value[:close.end()], value[close.end():]
        return ' '.join(ANCHOR_TOKEN.findall(head) + [tail.lstrip(' \t:：')])
    # A single link can wrap the entire qualified title.
    return value


def dependency_operation(value):
    """In a compact table require an actual call target or an operation on an object."""
    text = EMPHASIS.sub('', ANCHOR_TOKEN.sub(' ', visible_text(value))).replace(SOURCE_OPERAND, '\ufffc')
    relation = DEPENDENCY_RELATION.search(text)
    if not relation:
        return False
    # A noun such as “访问控制服务” can start with a verb. Look for an
    # explicit code operand or a separate action before or after the relation.
    tail = text[relation.end():].lstrip()
    return (tail.startswith('\ufffc') or bool(DEPENDENCY_EFFECT.search(tail))
            or bool(DEPENDENCY_EFFECT.search(text, 0, relation.start())))


def table_description(schema, parts, names, binding, marked_ids):
    """Keep explanatory cells and any anchors carried by the identity."""
    headers = schema.headers
    present = [j for j, value in enumerate(parts[:len(headers)]) if value]
    values = []
    for j in present:
        name, value = headers[j], parts[j]
        if j in schema.dependencies:
            if not schema.descriptions and dependency_operation(value):
                values.append(value)
            continue
        # With a populated ID and a dedicated description, the feature cell
        # is a display name even when it starts with an alias ("Run task").
        if FEATURE_COLUMN.fullmatch(name) and not (binding.explicit_id is not None and schema.descriptions):
            if j in binding.qualified_columns:
                values.append(qualified_description(value))
            else:
                values.append(feature_description(value, names, binding, marked_ids[j] if marked_ids else None))
        elif j in schema.identity:
            values.extend(ANCHOR_TOKEN.findall(value))
        elif CATEGORY_COLUMN.fullmatch(name) or REVIEW_COLUMN.fullmatch(name):
            continue
        elif STATUS_COLUMN.fullmatch(name) or j in schema.descriptions:
            plain = EMPHASIS.sub('', ANCHOR_TOKEN.sub('', visible_text(value))).strip()
            if not METRIC.fullmatch(plain):
                values.append(value)
        else:
            values.extend(ANCHOR_TOKEN.findall(value))
    return '\n'.join(values)


def unwrap_anchors(value):
    """Pair emphasis inside a complete entry, including soft line breaks."""
    if '\x00' not in value:
        return value
    # The same emphasis may enclose a colon or the entire navigation prompt.
    # Peel only paired wrappers starting at a link, leaving literal IDs intact.
    while True:
        value, count = EMPHASIZED_ANCHOR.subn(r'\2', value)
        if not count:
            return value


def expand_anchors(value, offset):
    """Expand markers after slicing the original row or cell, before grouping."""
    return re.sub('\x00', lambda m: f'\x00{offset + m.start()}\x00', value)


def adjacent_entry(previous, line, names):
    """Legacy paragraphs can put separately labelled sentences on adjacent lines."""
    lead = line.lstrip()
    return ((re.search(r'[。！？.!?]\s*$', previous) or ANCHOR_TOKEN.fullmatch(previous.strip()))
            and (lead.startswith('\x00') or (names and names.starts(lead))))


def authored_rows(text, names=None, list_items=None, *, tables=None, offset=0, dependency_section=False):
    """Yield the source offset, optional table subject and text of each entry."""
    if tables is None:
        tables = {b.start: b.table for b in document_blocks(text) if b.table}
    pending, entry_start = [], offset
    table = None
    for raw in text.splitlines(keepends=True):
        start, offset = offset, offset + len(raw)
        layout = tables.get(start)
        line = raw.rstrip('\r\n')
        if layout or THEMATIC_BREAK.fullmatch(line):
            if pending:
                yield entry_start, None, unwrap_anchors('\n'.join(pending))
                pending = []
            if not layout or layout.kind == 'delimiter':
                continue
            if layout.kind == 'header':
                table = TableSchema.from_header(layout, dependency_section)
            elif table is not None:
                parts = [unwrap_anchors(expand_anchors(line[a:b], start + a)).strip() for a, b in layout.cells]
                binding = table_identity(table, layout.cell_text or parts, names)
                marked = layout.marked_ids if isinstance(layout, RenderedTableRow) else ()
                description = table_description(table, parts, names, binding, marked)
                yield start, None if table.auxiliary or not table.identity else binding, description
            continue
        table = None
        line = expand_anchors(line, start)
        item = LIST_ITEM.match(line)
        if list_items is not None:
            item = start in list_items and list_items[start][0]
        new_entry = (pending and not LIST_ITEM.match(pending[0])
                     and adjacent_entry(pending[-1], line, names))
        if pending and (not line.strip() or item or new_entry or line.lstrip().startswith(('|', '>'))):
            yield entry_start, None, unwrap_anchors('\n'.join(pending))
            pending = []
        if line.strip() and not (line.strip().startswith('|') and line.strip().endswith('|')):
            if not pending:
                entry_start = start
            pending.append(line)
    if pending:
        yield entry_start, None, unwrap_anchors('\n'.join(pending))


def row_label(row, names, anchors=None, *, claim=False):
    """Read the label of a list item or paragraph without scanning its body."""
    lead = re.sub(r'^\[[ xX]\]\s*', '', LIST_ITEM.sub('', row)).lstrip(' \t>')
    first = ANCHOR_TOKEN.match(lead) if anchors else None
    if first and anchors[first[0]][1] and not lead[first.end():].lstrip().startswith(('（', '(')):
        return anchors[first[0]][1], '', row
    if names and (pair := qualified_label(lead, names)):
        return pair.capability_id, pair.title, lead[pair.end:]
    if first:
        return anchors[first[0]][1], '', row
    if names:
        lead = names.unwrap_entry(lead)
        if match := names.pattern.match(lead):
            tail = lead[match.end():]
            # In a claim, an ordinary sentence can begin with a dependency.
            # A list or explicit delimiter makes the alias a declaration.
            declared = not claim or LIST_ITEM.match(row) or match['separator'] or tail.lstrip().startswith((':', '：'))
            return names.subject(lead) if declared else None, match['name'], tail
    return None, '', row


def explanation_error(prose, names=None, *, tables=None, offset=0, expected_capability=None, declarations=()):
    """Require prose and check all declared identities, even after a valid row."""
    if tables is None:
        # Standalone callers supply Markdown. Document and claim slices already
        # have all headings masked and carry their original table positions.
        view = document_prose(prose, names)
        prose, tables = view.named, view.tables
        declarations = view.declarations
    if expected_capability:
        for _, declared in declarations:
            if declared != expected_capability:
                return f'confirmed claim capability mismatch: registered {expected_capability}, found {declared}'
    rows = authored_rows(prose, names, tables=tables, offset=offset)
    explained = False
    for _, identity, row in rows:
        if identity is None:
            declared, _, row = row_label(row, names, claim=bool(expected_capability))
        else:
            declared = identity.explicit_id or identity.subject or identity.unresolved_feature
        if expected_capability and declared and declared != expected_capability:
            return f'confirmed claim capability mismatch: registered {expected_capability}, found {declared}'
        explained = explained or explains_row(row, names)
        if explained and not expected_capability:
            break
    if not explained:
        return 'confirmed claim needs a visible explanation in addition to source citations'
    return None


def has_explanation(prose, names=None, *, tables=None, offset=0, expected_capability=None, declarations=()):
    return explanation_error(prose, names, tables=tables, offset=offset, expected_capability=expected_capability,
                             declarations=declarations) is None


@dataclass(frozen=True)
class DocumentProse:
    links: list[Link]
    visible: str
    active: str
    list_items: dict[int, tuple[int, ...]]
    dividers: set[int]
    narrative: str
    named: str
    anchors: list[tuple[int, int, str, str | None]]
    tables: dict[int, TableRow]
    headings: list[tuple[Heading, str]]
    declarations: list[tuple[int, str]]
    paragraphs: list[tuple[int, int]]

    @cached_property
    def status(self):
        """Keep visible link labels and source offsets for status declarations."""
        return visible_status(self.links, self.visible)

    def declarations_in(self, start, end):
        first = bisect_left(self.declarations, (start,))
        return self.declarations[first:bisect_left(self.declarations, (end,), first)]


def heading_subject(title, names):
    """An explicit heading can declare an ID, but a generic subheading need not."""
    if pair := qualified_label(title, names):
        return pair.capability_id
    match = names.pattern.match(title)
    if match:
        tail = title[match.end():]
        if not tail or tail.lstrip().startswith(('：', ':')) or (match['name'] in names.ids and tail[0].isspace()):
            return names.subject(title)
    return None


def dependency_tables(titles, tables):
    """Compute heading scope before claim and section slicing remove the outline."""
    depth = None
    heading = 0
    for pos, layout in tables.items():
        if layout.kind != 'header':
            continue
        while heading < len(titles) and titles[heading][0].end <= pos:
            h, title = titles[heading]
            if depth is None or h.level <= depth:
                depth = h.level if DEPENDENCY_LABEL.match(title) else None
            heading += 1
        if depth is not None:
            yield pos


def formatted_label(labels, start, end, code):
    """Render a structural label, protecting literal code from emphasis and entities."""
    pieces, literals = [], []
    for opening in range(start, end):
        if opening not in code:
            continue
        a, b = code[opening]
        pieces.extend((labels[start:opening].replace(MARKUP, ''), MARKUP))
        literal = labels[a:b].replace('\n', ' ')
        if literal.startswith(' ') and literal.endswith(' ') and literal.strip(' '):
            literal = literal[1:-1]
        literals.append(literal)
        start = b
    pieces.append(labels[start:end].replace(MARKUP, ''))
    value = visible_text(''.join(pieces)).replace('\n', ' ')
    value = re.sub(r'(\*{1,3}|~~)(.*?)\1', r'\2', value)
    value = re.sub(r'(?<![\w\\])(_{1,3})(?![\s_])(.+?)(?<![\s_])\1(?!\w)', r'\2', value)
    codes = iter(literals)
    return re.sub(MARKUP, lambda _: next(codes), value).strip()


def document_prose(text, names=None, references=None):
    """Use the same prose and identity masks for claims and feature sections."""
    headings, tables, code, labels = [], {}, {}, []
    items, dividers, autolinks, list_spans = {}, set(), {}, {}
    document = parse_document(text, references=references, headings=headings, tables=tables, code_spans=code,
                              list_items=items, dividers=dividers, autolinks=autolinks, list_spans=list_spans)
    links = document_links(text, document, labels, autolinks)
    visible = document.visible
    # In prose keep only numeric measures and opaque code operands after
    # verbs. Full literals belong to structural labels, never explanations.
    plain = list(with_measurements(visible, text, code).replace('\ufffc', ' ').replace(SOURCE_OPERAND, ' '))
    for a, b in code.values():
        labels[a:b] = text[a:b]
    for action in CODE_OPERAND.finditer(text):
        opening = action.end()
        if opening in code:
            a, b = code[opening]
            # Require a letter or identifier character, not just counts such
            # as 2/15. Paths and identifiers may contain non-ASCII letters.
            operand = text[a:b].strip()
            if re.fullmatch(r'(?=.*[^\W\d])[\w./:-]+(?:\(\))?', operand):
                suffix = PurePosixPath(operand.partition(':')[0]).suffix.lower()
                plain[opening] = SOURCE_OPERAND if suffix in SOURCE_EXTS else '\ufffc'
    labels = ''.join(labels)
    rendered_titles = [(h, formatted_label(labels, h.title_start, h.title_end, code)) for h in headings]
    titles = [(h, title) for h, title in rendered_titles if h.level]
    # Headings and linked labels must not supply prose, but their explicit
    # declarations still constrain any claim containing the original offset.
    declarations = []
    for h, title in rendered_titles:
        if not h.level:
            title = LIST_ITEM.sub('', title).lstrip(' >#\t')
        if names and (cid := heading_subject(title, names)):
            declarations.append((h.start, cid))
    auxiliary = set(dependency_tables(titles, tables))
    marked = {}
    if tables and names:
        marked = {opening: text[a:b].strip() for opening, (a, b) in code.items()}
        marked.update({link.start: formatted_label(labels, link.start, link.end, code)
                       for link in links if not link.image})
    for pos, layout in tables.items():
        if layout.kind == 'header' or (names and layout.kind == 'body'):
            cells = tuple(formatted_label(labels, pos + a, pos + b, code) for a, b in layout.cells)
            starts = (pos + b - len(text[pos + a:pos + b].lstrip(' \t*~')) for a, b in layout.cells)
            tables[pos] = RenderedTableRow(layout.kind, layout.cells, layout.overflow, cells,
                                           tuple(marked.get(start) for start in starts), pos in auxiliary)
    narrative = list(prose_mask(links, ''.join(plain)))
    if names:
        for a, b in code.values():
            if text[a:b].strip().casefold() in names.aliases:
                plain[a:b] = text[a:b]
        named = list(prose_mask(links, ''.join(plain)))
    else:
        named = narrative
    # A list introduced as unreviewed cannot supply behavior or claim navigation.
    # Keep visible links and source offsets intact for verification and relocation.
    excluded = []
    for start, (lead, end) in list_spans.items():
        if excluded and start < excluded[-1][1]:
            continue
        if introduces_exclusions(''.join(narrative[lead.start:lead.end])):
            excluded.append((start, end))
            blank(narrative, start, end)
            if names:
                blank(named, start, end)
    anchors, heading, paragraph = [], 0, 0
    exclusion = 0
    for link in links:
        if link.image:
            continue
        while exclusion < len(excluded) and excluded[exclusion][1] <= link.start:
            exclusion += 1
        if exclusion < len(excluded) and excluded[exclusion][0] <= link.start:
            continue
        while heading < len(headings) and headings[heading].end <= link.start:
            heading += 1
        if heading < len(headings) and link.start >= headings[heading].start:
            continue
        label = labels[link.start:link.end].replace(MARKUP, ' ') if names else ''
        # A linked ID is still the first field of a combined feature cell.
        # Keep only an exact alias, so arbitrary link text cannot supply prose.
        if names and names.pattern.fullmatch(visible_text(label).strip()):
            named[link.start:link.end] = label
        if names:
            # Resolve a declaration from the whole rendered prefix. A link
            # may end before the parenthesized ID or include its separator.
            while document.paragraphs[paragraph][1] <= link.start:
                paragraph += 1
            begin, end = document.paragraphs[paragraph]
            prefix = LIST_ITEM.sub('', visible[begin:link.start]).strip(' \t>*_~')
            prefix = re.sub(r'^\[[ xX]\]\s*', '', prefix)
            if begin not in document.cell_starts and not prefix:
                rendered = formatted_label(labels, link.start, end, code)
                pair = qualified_label(rendered, names)
                if pair:
                    declarations.append((link.start, pair.capability_id))
                elif (match := names.pattern.match(rendered)) and rendered[match.end():].lstrip().startswith(('：', ':')):
                    if cid := names.subject(rendered):
                        declarations.append((link.start, cid))
        if link.target.startswith('#') and link.target[1:]:
            subject = names.subject(label) if names else None
            anchors.append((link.start, link.end, unquote(link.target[1:]), subject))
    for h in headings:
        blank(narrative, h.start, h.end)
        if names:
            blank(named, h.start, h.end)
    paragraphs = [(a, b) for a, b in document.paragraphs if a not in document.cell_starts]
    return DocumentProse(links, visible, document.with_markers(visible), items, dividers,
                         ''.join(narrative), ''.join(named), anchors, tables, titles, sorted(declarations), paragraphs)


def feature_rows(section, names):
    """Keep local link positions until rows are grouped. Claim text has its own binding."""
    plain = list(section.named_prose.replace('\x00', ' '))
    anchors = {}
    # Leave one marker at each link start, preserving original offsets through
    # list grouping and table slicing, including multiline link destinations.
    for start, end, target, label_subject in section.anchors:
        token = f'\x00{start}\x00'
        anchors[token] = target, label_subject
        # A destination or title can occupy entire continuation lines. Fold
        # these into the marker without changing any subsequent source offset.
        plain[start:end] = ' ' * (end - start)
        plain[start] = '\x00'
    for pos, identity, row in authored_rows(''.join(plain), names, section.list_items, tables=section.tables):
        tokens = ANCHOR_TOKEN.findall(row)
        targets = frozenset(anchors[token][0] for token in tokens)
        if identity is None:
            subject, display, description = row_label(row, names, anchors)
        else:
            subject = identity.subject if names else None
            display, description = identity.display_name, row
        yield pos, subject, display, ANCHOR_TOKEN.sub(' ', description), targets, identity is not None


def feature_entries(section, names, heading):
    """Resolve the owner of a row before evaluating its explanation or links."""
    owners = {}

    for pos, subject, display, row, links, has_identity_column in feature_rows(section, names):
        new_item, items = section.list_items.get(pos, (False, ()))
        if section.dividers and section.dividers[0] < pos:
            heading = None
            if items and not has_identity_column:
                # A thematic break does not end the Markdown list, but it
                # does end the feature. Only newer items can supply a subject.
                boundary = section.dividers[bisect_left(section.dividers, pos) - 1]
                items = items[bisect_left(items, boundary):]
                if not items:
                    continue
        # An item that starts with a heading has no prose row of its own.
        # Its body still belongs to the nearest enclosing feature item.
        owner = next((owners[item] for item in reversed(items) if item in owners), None)
        if pos in section.tables and not has_identity_column:
            # Auxiliary tables (e.g. dependencies and their uses) can expand
            # an existing subject but cannot introduce a capability by link.
            subject = owner or heading
            if not subject:
                continue
        elif has_identity_column and names:
            # A missing or unknown table identity is not an anonymous link.
            # Never infer it from dependencies in a different column.
            if subject is None:
                continue
            items = ()
        elif items:
            # A new item may name its own capability. Paragraphs, quotes and
            # nested steps otherwise keep the enclosing entry's subject.
            if new_item:
                owner = owners[items[-1]] = subject or owner
            subject = owner
        subject = subject or heading
        yield FeatureEntry(section.start + pos, subject, display or subject or '', row, links,
                           tuple(section.start + item for item in items))
