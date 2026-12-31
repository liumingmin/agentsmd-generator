"""Compatibility reader for unversioned, strict-v1 and strict-v2 guide prose."""
from bisect import bisect_left
from dataclasses import dataclass, replace
import re

from claimids import capability_claims
from explanation import SECTIONS, explains_row, uncertainty_label
from explanation import review_note as review_note  # Compatibility for existing script imports.
from feature_entries import authored_rows as authored_rows
from feature_entries import CapabilityNames, document_prose, feature_entries, has_explanation
from markdownlinks import TableRow, active_mask, blank, normalize_newlines, parse_document
from reviewstate import TEST_STATUSES, test_prompt


# Exact legacy prompts, not general words such as TODO/unknown/待核实.
LEGACY = ('待核实：根据关键实现补充流程。', '待核实：记录命令来源、前提及真实执行状态。',
          '待核实：阅读双方调用位置后补充。', '待核实：尚未完成实现阅读。',
          '待核实：根据项目入口说明用途与使用者。', '待核实：根据归属实现说明职责与边界。',
          '待核实：根据具体能力说明触发、处理和结果。',
          '尚未登记的主要能力', '以下仅为阅读候选，不表示已确认。')
MARKER = re.compile(r'<!--\s*agentsmd:(?:placeholder\b|endplaceholder\b|draft-claim\b)[^>]*-->')
PLACEHOLDER_BLOCK = re.compile(r'<!--\s*agentsmd:placeholder\b[^>]*-->.*?<!--\s*agentsmd:endplaceholder\s*-->', re.S)
TEST_METADATA = re.compile(r'^[ \t]*(?:' + '|'.join(TEST_STATUSES) + r')[ \t]*(?:；.*)?$', re.M)


def without_navigation(text):
    """Omit generated statistics without shifting authored source positions."""
    if 'draft-navigation' not in text:
        return text
    span = parse_document(text).managed_span('draft-navigation')
    if not span:
        return text
    start, end = span
    return text[:start] + re.sub(r'[^\r\n]', ' ', text[start:end]) + text[end:]


def section_keys(text):
    prose = document_prose(without_navigation(text))
    titles = {title.casefold() for _, title in prose.headings}
    keys = set(re.findall(r'<!--\s*agentsmd:section\s+([a-z]+)\s*-->', prose.active))
    keys.update(key for key, aliases in SECTIONS.items() if titles.intersection(aliases))
    return keys


def has_section(text, key):
    return key in section_keys(text)


def index_claims(active, prose, confirmed_ids, names, owners, *, blocks=None):
    """Assign a whole claim to the deepest section containing both markers."""
    from evidence import BLOCK
    ids, parents = {}, []
    entries, anchors = list(prose.named), []
    heading = anchor = 0
    if blocks is None:
        blocks = BLOCK.finditer(active)
    for match in blocks:
        # Even an unconfirmed claim cannot independently describe another
        # capability through a dependency or link in one of its subsections.
        blank(entries, *match.span())
        anchors.extend(prose.anchors[anchor:bisect_left(prose.anchors, (match.start(),), anchor)])
        anchor = bisect_left(prose.anchors, (match.end(),), anchor)
        if confirmed_ids is not None and match[1] not in confirmed_ids:
            continue
        start, end = match.span(2)
        if unfinished_visible(match[2]) or not has_explanation(
                prose.named[start:end], names, tables=prose.tables, offset=start, expected_capability=owners.get(match[1]),
                declarations=prose.declarations_in(start, end)):
            continue
        # At the closing marker, an ancestor that started before the opening
        # marker contains the full claim. A sibling heading has popped it.
        while heading < len(prose.headings) and prose.headings[heading][0].start < match.end():
            current = prose.headings[heading][0]
            while parents and parents[-1].level >= current.level:
                parents.pop()
            parents.append(current)
            heading += 1
        owner = next((h.end for h in reversed(parents) if h.end <= match.start()), 0)
        ids.setdefault(owner, set()).add(match[1])
    anchors.extend(prose.anchors[anchor:])
    return ids, ''.join(entries), anchors


@dataclass(frozen=True)
class Section:
    """Aligned views of one heading and its body in the original document."""
    start: int
    level: int
    title: str
    visible_title: str
    body: str
    prose: str
    named_prose: str
    anchors: list[tuple[int, int, str, str | None]]
    list_items: dict[int, tuple[bool, tuple[int, ...]]]  # Offset -> (new item, enclosing offsets).
    dividers: list[int]
    tables: dict[int, TableRow]
    claim_ids: set[str]


def linked_feature_claims(targets, chunks):
    """Collect explained claims for each target and its descendants separately."""
    by_anchor = {anchor: set() for group, _ in targets for anchor in group}
    seen, parents = set(), []
    for section in chunks:
        level = section.level
        if not level:
            continue
        parents = [(depth, target) for depth, target in parents if depth < level]
        base = re.sub(r'[^\w -]', '', section.title).replace(' ', '-')
        anchor, suffix = base, 0
        while anchor in seen:
            suffix += 1
            anchor = f'{base}-{suffix}'
        seen.add(anchor)
        if anchor in by_anchor:
            parents.append((level, anchor))
        for _, target in parents:
            by_anchor[target].update(section.claim_ids)
    return by_anchor


def described_capabilities(section, capabilities, names, heading):
    """Bind each entry once. Dependencies mentioned after its subject do not count."""
    described = {cap['id'] for cap in capabilities if section.claim_ids.intersection(capability_claims(cap))}
    targets, item_links = set(), {}
    for entry in feature_entries(section, names, heading):
        subject, links, items = entry.capability_id, entry.links, entry.containers
        # An additional navigation link does not invalidate a description.
        # If the links themselves supply the evidence, resolve the whole entry once.
        if subject and explains_row(entry.description, names):
            described.add(subject)
        elif links and items:
            # Paragraphs and quoted continuations are still one list item.
            # Resolve anonymous entries only after gathering all their links.
            item_links.setdefault((items[-1], subject), set()).update(links)
        elif links:
            targets.add((links, subject))
    targets.update((frozenset(links), subject) for (_, subject), links in item_links.items())
    return described, targets


def reviewed_content(prose, names, text, test_record, *, confirmed_ids=None, feature_table=None):
    """Isolate independent prose, whole eligible claims and strict table cells once."""
    from evidence import BLOCK
    body = list(prose.narrative)
    # Use the parsed markers so code examples cannot open or close a region.
    for match in PLACEHOLDER_BLOCK.finditer(prose.active):
        blank(body, *match.span())
    # Match the original text of multiline/Markdown reasons before masking
    # inline code and links. The status line may also predate a test rerun.
    prompt = normalize_newlines(test_prompt(test_record or {}))
    for pattern in (re.compile(re.escape(prompt)), TEST_METADATA):
        for match in pattern.finditer(text):
            blank(body, *match.span())
    # Removing only the markers leaves the same automatic writing prompts.
    for prompt in LEGACY:
        for match in re.finditer(re.escape(prompt), prose.narrative):
            blank(body, *match.span())
    # Keep any independent lines before a status field. Its continuation
    # belongs to that field until the end of the Markdown paragraph.
    for a, b in prose.paragraphs:
        for line in prose.status[a:b].splitlines(keepends=True):
            if uncertainty_label(line):
                blank(body, a, b)
                break
            a += len(line)
    for pos, row in prose.tables.items():
        if row.kind == 'body':
            for a, b in row.cells:
                if uncertainty_label(prose.status[pos + a:pos + b]):
                    blank(body, pos + a, pos + b)
    described = False
    if feature_table:
        # A valid cell inside a generated placeholder still supplies no content.
        described = not feature_table.errors and any(
            explains_row(''.join(body[a:b]), names) for a, b in feature_table.descriptions)
        for span in feature_table.spans:
            blank(body, *span)
    # Claim-local headings end siblings but never declare required sections.
    # Use source spans even when inline code hides the entire Setext title.
    blocks = list(BLOCK.finditer(prose.active))
    outline, headings = list(prose.active), list(prose.headings)
    i = 0
    for match in blocks:
        blank(outline, *match.span())
        while i < len(headings) and headings[i][0].start < match.end():
            heading, _ = headings[i]
            if heading.end > match.start():
                headings[i] = (heading, '')
            i += 1
    view = replace(prose, named=''.join(body), anchors=[], headings=headings)
    claims, independent, _ = index_claims(prose.active, view, confirmed_ids or frozenset(), names, {}, blocks=blocks)
    return replace(view, active=''.join(outline), narrative=independent, named=independent), claims, described


def has_reviewed_content(prose, names, text, test_record, *, confirmed_ids=None, feature_table=None):
    reviewed, claims, described = reviewed_content(prose, names, text, test_record,
                                                   confirmed_ids=confirmed_ids, feature_table=feature_table)
    return bool(claims) or described or has_explanation(reviewed.narrative, names, tables=reviewed.tables)


def section_errors(text, root=False, confirmed_ids=None, capabilities=(), *, strict_table=None, sampled=False,
                   test_record=None, strict_v2=False):
    """Check for authored explanations, never claim to validate their semantics."""
    # Navigation and tables generated from indexes cannot stand in for prose.
    text = without_navigation(text)
    # Parse definitions across the whole document before splitting sections.
    # Use aligned masks: real markers declare purpose, links/code are not prose.
    names = CapabilityNames(capabilities) if capabilities else None
    prose = document_prose(text, names)
    table_issues, feature_table = [], None
    if strict_table is not None:
        # Strict coverage never follows titles, local anchors or prose aliases.
        from strict_features import review_table
        strict_v2 = not strict_table.get('legacy', False)
        feature_table = review_table(text, prose, names or CapabilityNames([]), **strict_table)
        table_issues = feature_table.errors
    if sampled or (strict_table and strict_table.get('partial')):
        if sampled and not has_reviewed_content(prose, names, text, test_record, confirmed_ids=confirmed_ids,
                                                feature_table=feature_table):
            table_issues.append('sampled guide needs reviewed content: add independent prose, a behavior '
                                'description or a verified confirmed claim outside generated placeholders')
        return table_issues
    owners = {cid: cap['id'] for cap in capabilities for cid in capability_claims(cap)}
    if strict_v2:
        prose, claims, _ = reviewed_content(prose, names, text, test_record, confirmed_ids=confirmed_ids,
                                            feature_table=feature_table)
        named_prose, anchors = prose.named, prose.anchors
    elif strict_table is not None:
        claims, named_prose, anchors = {}, prose.named, []
    else:
        claims, named_prose, anchors = index_claims(prose.active, prose, confirmed_ids, names, owners)
    list_items, dividers, active = prose.list_items, prose.dividers, prose.active
    chunks, level, title, visible_title, start = [], 0, '', '', 0

    def append_section(end):
        # Use the document parser's actual links, including reference links
        # defined outside this section. All other masks keep the same offsets.
        local = [(a - start, b - start, target, subject)
                 for a, b, target, subject in anchors[bisect_left(anchors, (start,)):bisect_left(anchors, (end,))]
                 if b <= end]
        # List padding is determined by the original source, before code spans
        # and link labels were replaced by spaces in the prose masks.
        items, tables, breaks, offset = {}, {}, [], start
        for raw in text[start:end].splitlines(keepends=True):
            if offset in dividers:
                breaks.append(offset - start)
            if offset in prose.tables:
                tables[offset - start] = prose.tables[offset]
            if offset in list_items:
                path = list_items[offset]
                items[offset - start] = (path[-1] == offset, tuple(p - start for p in path))
            offset += len(raw)
        chunks.append(Section(start, level, title, visible_title, active[start:end], prose.narrative[start:end],
                              named_prose[start:end], local, items, breaks, tables, claims.get(start, set())))

    for heading, label in prose.headings:
        append_section(heading.start)
        level = heading.level
        title = label.casefold()
        visible_title = label
        start = heading.end
    append_section(len(text))
    covered, parents = set(), []
    has_features, described, targets = False, set(), set()
    for section in chunks:
        level, body = section.level, section.body
        parents = [parent for parent in parents if parent[0] < level]
        declared = set(re.findall(r'<!--\s*agentsmd:section\s+([a-z]+)\s*-->', body))
        declared.update(key for key, aliases in SECTIONS.items() if section.title in aliases)
        # An unnamed scenario inherits its purpose; a nested Tests section has its own.
        purpose = declared or (parents[-1][1] if parents else set())
        feature_section = 'behavior' in purpose
        heading = names.subject(section.visible_title) if names and feature_section else None
        if not declared and not heading and parents:
            heading = parents[-1][2]
        # A divider also ends inherited ownership for subsequent subheadings.
        # Section purposes and dependency-table scoping still follow the outline.
        parents.append((level, purpose, heading))
        if section.dividers and heading:
            parents = [(depth, keys, None) for depth, keys, _ in parents]
        declared = set().union(*(sections for _, sections, _ in parents))
        if feature_section:
            has_features = True
        if unfinished_visible(body):
            continue
        if feature_section and strict_table is None:
            ids, bound = described_capabilities(section, capabilities, names, heading)
            # With a registry, the bound entries already established whether
            # there is authored behavior. Unregistered sections allow free prose.
            if ids or section.claim_ids or (not names and has_explanation(section.named_prose, tables=section.tables)):
                covered.add('behavior')
            described.update(ids)
            targets.update(bound)
        if declared - {'behavior'} and ((strict_v2 and section.claim_ids)
                                       or has_explanation(section.prose, tables=section.tables)):
            covered.update(declared - {'behavior'})
    if targets:
        by_anchor = linked_feature_claims(targets, chunks)
        if not capabilities and all(by_anchor.values()):
            covered.add('behavior')
        # One entry can document just its own capability, even when the
        # destination is an overview containing several confirmed claims.
        for group, subject in targets:
            candidates = {owners[cid] for target in group for cid in by_anchor[target] if cid in owners}
            if subject is None and len(candidates) == 1:
                subject = next(iter(candidates))
            if subject in candidates:
                described.add(subject)
                covered.add('behavior')
    missing = [cap for cap in capabilities if cap['id'] not in described]
    required = ('purpose', 'architecture', 'commands') if root else ('responsibility', 'behavior', 'collaboration', 'tests')
    if strict_table is not None:
        required = tuple(key for key in required if key != 'behavior')
    elif root and has_features:
        required += ('behavior',)
    errors = [f'document section missing or empty: {key}; add an explanation or a reason for non-applicability'
              for key in required if key not in covered]
    if strict_table is not None:
        errors.extend(table_issues)
    elif has_features:
        errors.extend(f'document section behavior needs a description or confirmed claim for capability {cap["id"]}'
                      for cap in missing)
    return errors


def unfinished(text):
    return unfinished_visible(active_mask(text, keep_comments=True))


def unfinished_visible(text):
    issues = []
    for number, line in enumerate(text.splitlines(), 1):
        if MARKER.search(line) or any(phrase in line for phrase in LEGACY):
            issues.append(f'unfinished draft placeholder at line {number}; replace with reviewed content')
    return issues
