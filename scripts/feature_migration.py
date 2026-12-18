"""Upgrade old feature lists in previews without assigning new review or claim status."""
from collections import defaultdict
from dataclasses import dataclass, replace
import re

from citations import citation
from completeness import without_navigation
from explanation import explains_row
from feature_entries import (CapabilityNames, DEPENDENCY_ACTION, ID_COLUMN, NAME_COLUMN, TableSchema,
                             adjacent_entry, compact_separator, document_prose, refers_to_dependency)
from markdownlinks import LIST_ITEM, TABLE_PIPE
from strict_features import HEADER, cells, feature_areas, feature_tables, is_feature_table, needs_features, row_id, sources

DESCRIPTION = {'说明', '行为', '描述', '行为说明', '用途', '核心行为与输出', '业务规则', 'description', 'behavior', 'rule'}
EVIDENCE = {'源码证据', '证据', '关键实现', 'source', 'evidence'}
QUALIFIED = re.compile(r'([^()（）：:，,。；;]+?)[（(]\s*`?([A-Za-z0-9_.:-]+)`?\s*[）)](.*)')
PLACEHOLDER = ('<!-- agentsmd:placeholder behavior -->\n待核实：根据具体能力说明触发、处理和结果。\n'
               '<!-- agentsmd:endplaceholder -->')


@dataclass(frozen=True)
class Candidate:
    cid: str
    title: str
    body: str
    links: str = ''


def split_label(raw, names):
    """Only accept delimited leading labels. Never infer a subject from dependencies."""
    value = LIST_ITEM.sub('', raw).strip()
    if value.startswith('['):
        links = document_prose(value).links
        if links and links[0].start == 0 and not links[0].image:
            link = links[0]
            label = link.label.strip('`')
            cid = names.subject(label) if names.pattern.fullmatch(label) else None
            if cid and not value[link.end:].lstrip().startswith(('(', '（')):
                return Candidate(cid, value[:link.end], value[link.end:].lstrip(' ：:'))
        return None
    pair = QUALIFIED.fullmatch(value)
    if pair and pair[2] in names.ids:
        title = pair[1].strip()
        if refers_to_dependency(title, pair[2], names) or DEPENDENCY_ACTION.search(title):
            return None
        if not re.search(r'[`\[\]<>]', title):
            return Candidate(pair[2], title, pair[3].lstrip(' ：:'))
        return None
    if value.startswith('`') and (end := value.find('`', 1)) > 0:
        label, tail = value[1:end], value[end + 1:]
        cid = names.exact(label)
    else:
        match = names.pattern.match(value)
        if not match:
            return None
        label, tail = match['name'], value[match.end():]
        if tail and tail[0] not in ' \t:：':
            return None
        cid = names.subject(label)
    return Candidate(cid, '', tail.lstrip(' \t:：')) if cid else None


def legacy_table(text, narrative, table, names, level):
    start, header = table[0]
    if TableSchema.from_header(header, False).auxiliary:
        return [], None
    headers = [v.casefold() for v in header.cell_text]

    def column(predicate):
        matches = [i for i, name in enumerate(headers) if predicate(name)]
        return matches[0] if len(matches) == 1 else None

    identity = column(ID_COLUMN.fullmatch)
    title = column(NAME_COLUMN.fullmatch)
    body = column(DESCRIPTION.__contains__)
    evidence = column(EVIDENCE.__contains__)
    if identity is None and title is None:
        return [], None
    if sum(bool(ID_COLUMN.fullmatch(name)) for name in headers) > 1:
        return [], None
    extras = [i for i in range(len(headers)) if i not in (identity, title, body, evidence)]
    notes = []
    if extras:
        def note_row(key, values):
            return '| ' + ' | '.join([key] + [values[i] for i in extras]) + ' |'

        notes = ['#' * (level or 2) + ' 补充记录', '', note_row('能力 ID', cells(text, start, header)),
                 note_row('---', ['---'] * len(headers))]
    candidates = []
    for pos, layout in table[2:]:
        values = cells(text, pos, layout)
        if len(values) != len(headers) or layout.overflow is not None:
            return [], None
        explicit = values[identity] if identity is not None else ''
        name = values[title] if title is not None else ''
        detail = values[body] if body is not None else ''
        links = values[evidence] if evidence is not None else ''
        if explicit:
            cid = row_id(explicit)
            if cid not in names.ids:
                return [], None
            if body is None and title is not None:
                marked = split_label(name, names)
                if marked and marked.cid == cid and name.startswith('`'):
                    name, detail = '', marked.body
                else:
                    a, b = layout.cells[title]
                    raw = text[pos + a:pos + b]
                    split = compact_separator(narrative[pos + a:pos + b], names, cid)
                    if split is not None and raw[:split].strip():
                        name, detail = raw[:split].strip(), raw[split + 1:].strip()
        else:
            item = split_label(name, names)
            if not item or (item.body and body is not None):
                return [], None
            cid, name = item.cid, item.title
            detail = item.body if body is None else detail
        candidates.append(Candidate(cid, name, detail, links))
        if extras:
            notes.append(note_row(f'`{cid}`', values))
    return candidates, '\n'.join(notes)


def paragraph_entries(raw, named, items, names):
    """Bind only the first line of an entry. Fold its soft breaks without losing the suffix."""
    lines, labels = raw.splitlines(), named.splitlines()
    first = 0
    for end in range(1, len(lines) + 1):
        if end < len(lines) and (items or not adjacent_entry(labels[end - 1], labels[end], names)):
            continue
        item = split_label(lines[first], names)
        if item and end > first + 1:
            tail = ' '.join(line.strip() for line in lines[first + 1:end])
            item = replace(item, body=(item.body + ' ' + tail).strip())
        yield item
        first = end


def legacy_rows(text, active, view, area, tables, names):
    """Migrate top-level entries. Preserve unmapped blocks, examples and complex lists."""
    body = text[area.start:area.end].strip()
    # Descendant tables can list dependencies named after registered abilities.
    # Only migrate rows directly under the feature heading.
    tables = [t for t in tables if area.start <= t[0][0] < area.end]
    if tables:
        if len(tables) != 1:
            return [], None
        table = tables[0]
        end = text.find('\n', table[-1][0])
        fragment = text[table[0][0]:len(text) if end == -1 else end].strip()
        rows, notes = legacy_table(text, view.narrative, table, names, area.level)
        return rows, notes if body == fragment else None
    rows = []
    cursor, notes = area.start, ''
    for start, end in view.paragraphs:
        if start < area.start or end > area.end:
            continue
        raw = text[start:end]
        if not raw.strip():
            continue
        items = view.list_items.get(start, ())
        if ((items and items != (start,)) or raw.startswith((' ', '\t', '>')) or '<' in raw
                or not active[start:end].strip() or not view.named[start:end].strip()):
            continue
        if text[cursor:start].strip():
            notes = None
        for item in paragraph_entries(raw, view.named[start:end], items, names):
            if item:
                rows.append(item)
            else:
                notes = None
        cursor = end
    return rows, notes if not text[cursor:area.end].strip() else None


def legacy_headings(text, areas, active, parent, names):
    """Keep the original heading and its anchor. Copy only a single visible paragraph."""
    for area in areas:
        if area.start <= parent.start or area.primary or area.level != parent.level + 1:
            continue
        if not names.pattern.fullmatch(area.title):
            continue
        cid = names.subject(area.title)
        raw = text[area.start:area.end].strip()
        if (cid and raw and '\n' not in raw and '<' not in raw and not raw.startswith(('>', '|'))
                and active[area.start:area.end].strip()):
            yield Candidate(cid, area.title, raw)


def cell(value):
    return TABLE_PIPE.sub(r'\\|', ' '.join(value.splitlines()))


def upgrade(root, module, text, claims, *, legacy, write=False):
    caps = module.get('review', {}).get('capabilities', [])
    if not needs_features(module):
        return text
    if write and legacy:
        raise ValueError(f"{module['id']}: legacy feature migration requires a preview; run draft.py without --write")
    names = CapabilityNames(caps) if caps else None
    view = document_prose(without_navigation(text), names)
    areas, active = feature_areas(view)
    tables = feature_tables(text, view, areas, active)
    strict = [t for t in tables if is_feature_table(text, t)]
    if len(strict) > 1:
        raise ValueError(f"{module['id']}: duplicate strict-v1 feature tables, merge them in the preview")
    candidates = defaultdict(list)
    area = next((area for area in areas if area.primary), None)
    notes = None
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
        end = start
        rows = []
    else:
        if write:
            raise ValueError(f"{module['id']}: creating a strict feature table requires a preview; run draft.py without --write")
        if area and text[area.start:area.end].strip() == PLACEHOLDER:
            text = text[:area.start] + text[area.end:]
        elif area and names and legacy:
            entries, notes = legacy_rows(text, active, view, area, tables, names)
            entries.extend(legacy_headings(text, areas, active, area, names))
            for item in entries:
                candidates[item.cid].append(item)
        start = area.start if area else len(text)
        end = start
        rows = [HEADER]
    refs = sources(module, claims)
    for cap in caps:
        cid = cap['id']
        if row_id(cid) != cid:
            raise ValueError(f"{module['id']}: invalid capability ID {cid!r}")
        items = candidates[cid]
        item = items[0] if len(items) == 1 else None
        if not item or not explains_row(document_prose(item.body).narrative, names):
            notes = None
            item = Candidate(cid, '', '')
        links = item.links or '、'.join(citation(root, module['document'], r) for r in refs[cid].values())
        title = item.title or cap.get('title', '')
        rows.append(f'| `{cid}` | {cell(title)} | {cell(item.body)} | {cell(links)} |')
    if strict:
        return text[:start] + '\n' + '\n'.join(rows) + text[end:]
    if notes is not None:
        end = area.end
        if notes:
            rows.extend(('', notes))
    prefix = '\n' if area else '\n\n## 功能点清单\n\n'
    return text[:start] + prefix + '\n'.join(rows) + '\n\n' + text[end:]
