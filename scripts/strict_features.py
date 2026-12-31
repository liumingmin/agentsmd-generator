"""Versioned feature tables. Only registered IDs and claim ranges establish ownership."""
from bisect import bisect_left
from dataclasses import dataclass
import re

from citations import LABEL, citation, validate_visible_citations
from claimids import capability_claims
from markdownlinks import TABLE_PIPE, blank
from schemas import CAPABILITY_ID
from reviewblocks import has_body_text, nonempty

FORMAT = 'strict-v3'
PREVIOUS_FORMAT = 'strict-v2'
FORMATS = (FORMAT, PREVIOUS_FORMAT, 'strict-v1')
COLUMNS = ('能力 ID', '功能名称', '行为说明', '源码证据')
HEADER = '| ' + ' | '.join(COLUMNS) + ' |\n| --- | --- | --- | --- |'
IDENTIFIER = re.compile(rf'(`?)({CAPABILITY_ID.pattern})\1')


def strict_map(mapping):
    # Old preview sessions must be upgraded before publication. Only an existing
    # final map may still be inspected using the compatibility reader.
    return 'preview' in mapping or mapping.get('guide_format') in FORMATS


def needs_features(module, *, strict=True):
    """Strict parent guides with their own registry have the same obligations as leaves."""
    return bool(module.get('files') or (strict and module.get('review', {}).get('capabilities')))


def sources(module, claims):
    """Index only confirmed claims actually registered for this capability."""
    result = {}
    for cap in module.get('review', {}).get('capabilities', []):
        refs = result[cap['id']] = {}
        for cid in sorted(capability_claims(cap)):
            claim = claims.get(cid, {})
            if (claim.get('status') != 'confirmed' or claim.get('module') != module['id']
                    or claim.get('document') != module['document'] or claim.get('capability') != cap['id']):
                continue
            for ref in claim['evidence']:
                refs[ref['path'], ref['line'], ref.get('end_line', ref['line'])] = ref
    return result


@dataclass(frozen=True)
class FeatureArea:
    start: int
    end: int
    primary: bool


def feature_areas(view):
    """Find feature sections outside claims, preserving original offsets."""
    from evidence import BLOCK
    from explanation import SECTIONS
    active = list(view.active)
    claims = [match.span() for match in BLOCK.finditer(view.active)]
    for span in claims:
        blank(active, *span)
    active = ''.join(active)
    claim_index = 0
    parents, areas = [], []
    start, level, title = 0, 0, ''
    claim_heading = False
    for heading, label in [*view.headings, (None, '')]:
        if heading and not label and not view.active[heading.start:heading.end].strip():
            continue
        end = heading.start if heading else len(active)
        while parents and parents[-1][0] >= level:
            parents.pop()
        markers = list(re.finditer(r'<!--\s*agentsmd:section\s+([a-z]+)\s*-->', active[start:end]))
        keys = {m[1] for m in markers}
        # Claim headings still close siblings and can start unrelated sections.
        # Only an outside heading or marker can introduce a feature table.
        keys.update(k for k, aliases in SECTIONS.items() if title.casefold() in aliases
                    and not (claim_heading and k == 'behavior'))
        feature = 'behavior' in keys if keys else bool(parents and parents[-1][1])
        if feature:
            offset = max((m.end() for m in markers if m[1] == 'behavior'), default=0)
            areas.append(FeatureArea(start + offset, end, bool(keys)))
        parents.append((level, feature))
        if heading:
            start, level, title = heading.end, heading.level, label
            # A Setext title made entirely of inline code can be blank in both
            # prose masks. Use the actual spans for claim membership.
            while claim_index < len(claims) and claims[claim_index][1] <= heading.start:
                claim_index += 1
            claim_heading = claim_index < len(claims) and claims[claim_index][0] < heading.end
    return areas, active


def feature_tables(text, view, areas, active):
    """Only top-level visible tables, never code, claims or nested list examples."""
    index = 0
    tables, current = [], None
    for pos, layout in view.tables.items():
        while index < len(areas) and pos >= areas[index].end:
            index += 1
        if index == len(areas):
            break
        if pos < areas[index].start:
            continue
        if layout.kind == 'header':
            current = None
            if pos in view.list_items or not layout.cells or not active[pos:pos + layout.cells[-1][1]].strip():
                continue
            if '>' in text[pos:pos + layout.cells[0][0]]:
                continue
            current = [(pos, layout)]
            tables.append(current)
        elif current is not None:
            current.append((pos, layout))
    return tables


def cells(text, pos, layout):
    return tuple(text[pos + a:pos + b].strip() for a, b in layout.cells)


def is_feature_table(text, table):
    pos, layout = table[0]
    return cells(text, pos, layout) == COLUMNS


def overlaps_claim(table, view, active):
    """Compare the entire table with the aligned mask that excludes claim blocks."""
    start = table[0][0]
    end = view.active.find('\n', table[-1][0])
    if end < 0:
        end = len(active)
    return view.active[start:end] != active[start:end]


def row_id(value):
    match = IDENTIFIER.fullmatch(value)
    return match[2] if match else None


def evidence_errors(root, document, text, start, end, links, allowed):
    """A cell holds visible numbered Markdown links, separated by whitespace or punctuation."""
    refs, cursor = [], start
    for link in links:
        match = LABEL.fullmatch(link.label)
        if link.image or not match or text[cursor:link.start].strip(' \t、,，;；') or link.end > end:
            return ['source evidence needs only visible path and line links']
        path, first, last = match.groups()
        key = path, int(first), int(last or first)
        if key not in allowed:
            return [f'citation not in confirmed capability evidence: {link.label}']
        refs.append(dict(path=path, line=key[1], end_line=key[2]))
        cursor = link.end
    if not refs or text[cursor:end].strip(' \t、,，;；'):
        return ['missing visible citation with path and line in source evidence']
    return validate_visible_citations(root, document, links, '', refs)


@dataclass(frozen=True)
class FeatureTableReview:
    errors: list[str]
    spans: list[tuple[int, int]]
    descriptions: list[tuple[int, int]]


def structured_tables(view):
    """Only a top-level four-column table in the explicit behavior block."""
    area = view.contents.get('behavior')
    if not area:
        return []
    areas = [FeatureArea(area.start, area.end, True)]
    return [table for table in feature_tables(view.text, view, areas, view.active)
            if is_feature_table(view.text, table)]


def review_table(text, view, names, root, document, allowed=None, *, partial=False, legacy=False, structured=False):
    """Keep validated behavior cells separate from general prose and navigation."""
    if structured:
        tables, ids = structured_tables(view), names
    else:
        from explanation import explains_row, uncertainty_label
        areas, active = feature_areas(view)
        tables = [t for t in feature_tables(text, view, areas, active) if is_feature_table(text, t)]
        ids = names.ids
    errors, seen = [], set()
    spans, descriptions = [], []
    if len(tables) != 1:
        errors.append(f'document section behavior requires exactly one {FORMAT if structured else PREVIOUS_FORMAT} table: ' + ' | '.join(COLUMNS))
    starts = [link.start for link in view.links]
    newlines = [m.start() for m in re.finditer(r"\n", text)]
    for table in tables:
        end = text.find('\n', table[-1][0])
        spans.append((table[0][0], end if end >= 0 else len(text)))
        if not structured and overlaps_claim(table, view, active):
            line = bisect_left(newlines, table[0][0]) + 1
            errors.append(f'behavior line {line}: feature table overlaps claim; move the claim outside the table')
        for pos, layout in table[2:]:
            line = bisect_left(newlines, pos) + 1
            if len(layout.cells) != 4 or layout.overflow is not None:
                errors.append(f'behavior line {line}: expected four feature cells')
                continue
            raw = cells(text, pos, layout)
            cid = row_id(raw[0])
            if not cid or cid not in ids or layout.cell_text[0] != cid:
                errors.append(f'behavior line {line}: unknown or empty capability ID {raw[0]!r}')
                continue
            prefix = f'behavior line {line} for capability {cid}: '
            if cid in seen:
                errors.append(prefix + 'duplicate capability ID')
            seen.add(cid)
            title = layout.cell_text[1]
            if not nonempty(title):
                errors.append(prefix + 'empty feature name')
            description = cells(view.prose if structured else view.narrative, pos, layout)[2]
            if not partial or raw[2]:
                a, b = layout.cells[2]
                if structured:
                    if not has_body_text(description):
                        errors.append(f'behavior line {line} needs a visible description for capability {cid}')
                    else:
                        descriptions.append((pos + a, pos + b))
                elif not legacy and (label := uncertainty_label(view.status[pos + a:pos + b])):
                    errors.append(f'behavior line {line} needs a verified description for capability {cid}; '
                                  f'found visible status {label!r}')
                elif layout.cell_text[2] == title or not explains_row(description, names):
                    errors.append(f'behavior line {line} needs a visible description for capability {cid}')
                else:
                    descriptions.append((pos + a, pos + b))
            if partial and not raw[3]:
                continue
            a, b = layout.cells[3]
            links = view.links[bisect_left(starts, pos + a):bisect_left(starts, pos + b)]
            refs = (allowed or {}).get(cid, {})
            errors.extend(prefix + issue for issue in evidence_errors(root, document, text, pos + a, pos + b, links, refs))
    errors.extend(f'document section behavior missing strict row for capability {cid}' for cid in sorted(ids - seen))
    return FeatureTableReview(errors, spans, descriptions)


def table_errors(text, view, names, root, document, allowed=None, *, partial=False):
    return review_table(text, view, names, root, document, allowed, partial=partial).errors


def cell(value):
    return TABLE_PIPE.sub(r'\\|', ' '.join(value.splitlines()))


def ensure_table(root, module, text, claims, *, write=False):
    """Only initialize a table or add missing IDs. Never infer behavior from old prose."""
    from reviewblocks import ReviewDocument
    caps = module.get('review', {}).get('capabilities', [])
    if not needs_features(module):
        return text
    view = ReviewDocument(text)
    area = view.contents.get('behavior')
    if not area:
        raise ValueError(f"{module['id']}: missing behavior content block; create a preview")
    strict = structured_tables(view)
    if len(strict) > 1:
        raise ValueError(f"{module['id']}: duplicate {FORMAT} feature tables, merge them in the preview")
    if strict:
        table = strict[0]
        existing = {row_id(cells(text, pos, layout)[0]) for pos, layout in table[2:] if layout.cells}
        caps = [cap for cap in caps if cap['id'] not in existing]
        if not caps:
            return text
        if write:
            raise ValueError(f"{module['id']}: adding feature rows requires a preview; run draft.py without --write")
        start = text.find('\n', table[-1][0])
        if start < 0:
            start = len(text)
        rows = []
    else:
        if write:
            raise ValueError(f"{module['id']}: creating a strict feature table requires a preview; run draft.py without --write")
        start = area.start
        rows = [HEADER]
    refs = sources(module, claims)
    for cap in caps:
        cid = cap['id']
        if row_id(cid) != cid:
            raise ValueError(f"{module['id']}: invalid capability ID {cid!r}")
        links = '、'.join(citation(root, module['document'], ref) for ref in refs[cid].values())
        title = cap.get('title', '')
        rows.append(f'| `{cid}` | {cell(title)} |  | {cell(links)} |')
    if strict:
        return text[:start] + '\n' + '\n'.join(rows) + text[start:]
    return text[:start] + '\n' + '\n'.join(rows) + '\n' + text[start:]
