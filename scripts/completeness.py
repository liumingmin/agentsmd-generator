"""Reject unfinished generated scaffolding without banning documented uncertainty."""
import re
from urllib.parse import unquote
from markdownlinks import active_mask, analyze, blank, definition_data, references

# Exact legacy prompts, not general words such as TODO/unknown/待核实.
LEGACY = ('待核实：根据关键实现补充流程。', '待核实：记录命令来源、前提及真实执行状态。',
          '待核实：阅读双方调用位置后补充。', '待核实：尚未完成实现阅读。',
          '待核实：根据项目入口说明用途与使用者。', '待核实：根据归属实现说明职责与边界。',
          '待核实：根据具体能力说明触发、处理和结果。',
          '尚未登记的主要能力', '以下仅为阅读候选，不表示已确认。')
MARKER = re.compile(r'<!--\s*agentsmd:(?:placeholder\b|endplaceholder\b|draft-claim\b)[^>]*-->')

# Match review metadata as whole phrases. A feature may itself sample data or review orders.
REVIEW_NOTE = re.compile(
    r'(?:(?:审阅|阅读)(?:状态|范围)|(?:见|参见|详见|参考)?(?:源码(?:证据)?|证据|来源|实现位置)|'
    r'见|参见|详见|参考|待补充|待核实|抽样|未完成|'
    r'(?:本模块|本次|当前)?(?:仅|已|仅完成|已完成)?(?:抽样|部分|完整)(?:审阅|阅读|核对)(?:了?\s*\d+(?:/\d+)?\s*个文件)?|'
    r'(?:本次|此次|目前|当前)?(?:仅|只)(?:抽查|查看|阅读|审阅|核对)了?(?:部分|入口|核心|少量|若干)?(?:文件|源码|实现|入口)|'
    r'(?:其他|其余|剩余)(?:实现|文件|源码|入口)(?:仍|尚)?(?:待|未)(?:审阅|阅读|复核|核对)|'
    r'(?:尚未|未)(?:完成|覆盖)(?:整个|本)?模块(?:的?(?:审阅|阅读))?|'
    r'(?:已审阅|已读)\s*\d+(?:/\d+)?\s*个文件|'
    r'已登记完整审阅范围|仍须运行交付校验|'
    r'(?:review (?:status|scope)|(?:sampled|partial|complete|incomplete)(?: review)?(?: only)?|'
    r'(?:module )?review (?:is )?(?:incomplete|complete)|evidence|source(?: code)?|see|todo|unknown|n/a|na))', re.I)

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


def authored_rows(text):
    """Yield prose lines and authored table rows; retain cells belonging to each feature."""
    lines, table = text.splitlines(), False
    def cells(line):
        return [part.strip() for part in re.split(r'(?<!\\)\|', line.strip().strip('|'))]
    def separator(line):
        return '|' in line and all(re.fullmatch(r':?-{3,}:?', part) for part in cells(line))
    for i, line in enumerate(lines):
        if i + 1 < len(lines) and '|' in line and separator(lines[i + 1]):
            table = True
            continue
        if separator(line): continue
        if '|' not in line:
            table = False
            yield line
            continue
        if not table: continue  # An isolated table-like header is not a body.
        values = [part for part in cells(line) if part]
        if not values: continue
        if all(value.casefold() in ('todo', '待补充', '待核实', 'unknown', 'n/a', 'na', '-') for value in values): continue
        if all(re.fullmatch(r'[\d\s.,%+\-]+', value) for value in values[1:] or values): continue
        yield '\n'.join(values)


def authored_lines(text):
    return '\n'.join(authored_rows(text))


def narrative_text(links, visible):
    """Remove links from an aligned Markdown mask, including their labels."""
    prose = list(visible)
    for link in links:
        blank(prose, link.start, link.end)
    return ''.join(prose)


def has_explanation(prose):
    """Recognize authored text beyond citations, markup, counts and review status."""
    prose = re.sub(r'(?m)^\s*#{1,6}\s+[^\n]*', '', prose)
    prose = re.sub(r'</?[A-Za-z][\w:-]*(?:\s+[^<>]*)?\s*/?>', '', prose)
    prose = re.sub(r'(?m)^[ \t>]*(?:[-+*]|\d+[.)])\s+\[[ xX]\]\s*', '', prose)
    for phrase in re.split(r'[\n，,。.;；:：]+', authored_lines(prose)):
        phrase = phrase.strip(' \t\r#*>_`~-+!！?？()（）[]').strip()
        if re.search(r'[^\W\d_]', phrase) and not REVIEW_NOTE.fullmatch(phrase):
            return True
    return False


def has_section(text, key):
    text = re.sub(r'<!-- agentsmd:draft-navigation -->.*?<!-- agentsmd:enddraft-navigation -->', '', text, flags=re.S)
    text = active_mask(text, keep_comments=True)
    if re.search(r'<!--\s*agentsmd:section\s+' + re.escape(key) + r'\s*-->', text): return True
    titles = {t.strip().rstrip('#').strip().casefold() for t in re.findall(r'(?m)^#{1,6}\s+(.+)$', text)}
    return bool(titles & set(SECTIONS[key]))


def explained_claims(body, prose, confirmed_ids):
    """Read claim markers and their visible explanations from aligned masks."""
    from evidence import BLOCK
    ids = set()
    for match in BLOCK.finditer(body):
        start, end = match.span(2)
        if confirmed_ids is not None and match[1] not in confirmed_ids:
            continue
        if has_explanation(prose[start:end]) and not unfinished(match[2]):
            ids.add(match[1])
    return ids


def linked_feature_claims(feature_bodies, chunks, definitions, confirmed_ids):
    targets = {unquote(link.target[1:]) for body in feature_bodies for link in analyze(body, definitions)[0]
               if not link.image and link.target.startswith('#') and link.target[1:]}
    if not targets:
        return set()
    seen, claim_ids = set(), set()
    for level, title, _, body, prose, _ in chunks:
        if not level:
            continue
        base = re.sub(r'[^\w -]', '', title).replace(' ', '-')
        anchor, suffix = base, 0
        while anchor in seen:
            suffix += 1
            anchor = f'{base}-{suffix}'
        seen.add(anchor)
        if anchor in targets:
            ids = explained_claims(body, prose, confirmed_ids)
            if ids:
                targets.remove(anchor)
                claim_ids.update(ids)
    return set() if targets else claim_ids


def described_capabilities(title, body, prose, named_prose, capabilities, confirmed_ids):
    """Bind a feature by its reviewed claim, or by a named entry with authored prose."""
    claims = explained_claims(body, prose, confirmed_ids)
    rows = list(authored_rows(named_prose))
    described = set()
    for capability in capabilities:
        if claims.intersection(capability_claims(capability)):
            described.add(capability['id'])
            continue
        names = sorted({capability['id'], capability.get('title') or capability['id']}, key=len, reverse=True)
        # ASCII identifier boundaries also allow identifiers next to Chinese prose.
        aliases = '|'.join(re.escape(name) for name in names)
        pattern = re.compile(rf'(?<![A-Za-z0-9_])(?:{aliases})(?![A-Za-z0-9_])', re.I)
        if pattern.search(title) and has_explanation(prose):
            described.add(capability['id'])
        elif any(pattern.search(row) and has_explanation(pattern.sub(' ', row)) for row in rows):
            described.add(capability['id'])
    return described


def capability_claims(capability):
    ids = set(capability.get('claims', []))
    for aspect in capability.get('aspects', {}).values():
        if aspect.get('status') == 'covered':
            ids.update(aspect.get('claims', []))
    return ids


def section_errors(text, root=False, confirmed_ids=None, capabilities=()):
    """Check for authored explanations, never claim to validate their semantics."""
    # Navigation and tables generated from indexes cannot stand in for prose.
    text = re.sub(r'<!-- agentsmd:draft-navigation -->.*?<!-- agentsmd:enddraft-navigation -->', '', text, flags=re.S)
    # Parse definitions across the whole document before splitting sections.
    # Use aligned masks: real markers declare purpose, links/code are not prose.
    links, visible = analyze(text)
    narrative = narrative_text(links, visible)
    names = {name.casefold() for cap in capabilities for name in (cap['id'], cap.get('title')) if name}
    named_prose = narrative_text(links, definition_data(text, inline_names=names)[1]) if names else narrative
    active = active_mask(text, keep_comments=True)
    chunks, level, title, visible_title, start = [], 0, '', '', 0
    for heading in re.finditer(r'^(#{1,6})[ \t]+[^\n]+$', active, re.M):
        end = heading.start()
        chunks.append((level, title, visible_title, active[start:end], narrative[start:end], named_prose[start:end]))
        level = len(heading[1])
        title = text[end + level:heading.end()].strip().rstrip('#').strip().casefold()
        visible_title = named_prose[end + level:heading.end()].strip()
        start = heading.end()
    chunks.append((level, title, visible_title, active[start:], narrative[start:], named_prose[start:]))
    covered, parents = set(), []
    feature_bodies, described = [], set()
    for level, title, visible_title, body, prose, named in chunks:
        parents = [(depth, sections) for depth, sections in parents if depth < level]
        declared = set(re.findall(r'<!--\s*agentsmd:section\s+([a-z]+)\s*-->', body))
        declared.update(key for key, aliases in SECTIONS.items() if title in aliases)
        parents.append((level, declared))
        # An unnamed scenario inherits its purpose; a nested Tests section has its own.
        feature_section = 'behavior' in next((keys for _, keys in reversed(parents) if keys), set())
        declared = set().union(*(sections for _, sections in parents))
        if feature_section:
            feature_bodies.append(body)
        if unfinished(body):
            continue
        if feature_section and has_explanation(prose):
            covered.add('behavior')
            if capabilities:
                described.update(described_capabilities(visible_title, body, prose, named, capabilities, confirmed_ids))
        prose = authored_lines(prose)
        prose = re.sub(r'[\s#*>_`~\-:：;；.。]+', '', prose)
        if prose and prose.casefold() not in ('todo', '待补充', '待核实', 'unknown', 'n/a', 'na'):
            covered.update(declared - {'behavior'})
    missing = [cap for cap in capabilities if cap['id'] not in described]
    if feature_bodies and ('behavior' not in covered or missing):
        linked = linked_feature_claims(feature_bodies, chunks, references(text), confirmed_ids)
        if linked:
            covered.add('behavior')
            missing = [cap for cap in missing if not linked.intersection(capability_claims(cap))]
    required = ('purpose', 'architecture', 'commands') if root else ('responsibility', 'behavior', 'collaboration', 'tests')
    if root and feature_bodies:
        required += ('behavior',)
    errors = [f'document section missing or empty: {key}; add an explanation or a reason for non-applicability'
              for key in required if key not in covered]
    if feature_bodies:
        errors.extend(f'document section behavior needs a description or confirmed claim for capability {cap["id"]}'
                      for cap in missing)
    return errors


def unfinished(text):
    text = active_mask(text, keep_comments=True)
    issues = []
    for number, line in enumerate(text.splitlines(), 1):
        if MARKER.search(line) or any(phrase in line for phrase in LEGACY):
            issues.append(f'unfinished draft placeholder at line {number}; replace with reviewed content')
    return issues
