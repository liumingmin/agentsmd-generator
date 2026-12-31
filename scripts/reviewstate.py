"""Freeze explicit reading records against whole owned-source contents."""
import copy
import re
from datetime import datetime, timezone
from pathlib import Path
from artifacts import file_map, project_bytes, safe_path
from scanpolicy import digest
from schemas import mapping_errors, require

REVIEW_NOTES = {
    'sampled': '抽样审阅，未完成整个模块。',
    'complete': '已登记完整审阅范围；仍须运行交付校验。',
    'unreviewed': '待核实：尚未完成实现阅读。',
}
NO_SOURCES = '本节点不直接归属源码；实现阅读范围见子模块。'
STATUS_LABEL = '审阅状态：'
ROOT_HEADING = '## 模块地图'
MODULE_HEADING = '## 审阅状态与源码统计'
STATS_COLUMNS = ('源码类别（仅直接归属）', '文件', '索引符号')
TEST_STATUSES = ('not_reviewed', 'not_run', 'passed', 'failed', 'not_found', 'not_applicable')


def test_prompt(test):
    """Render the test metadata copied into a new module scaffold."""
    return f"{test.get('status', 'not_reviewed')}；{test.get('reason', '尚未审阅')}"


def complete_scope_error(module):
    """An overview may omit a reading record, but cannot declare a partial review."""
    scope = module.get('review', {}).get('scope', 'unreviewed')
    if scope == 'complete' or (not module['files'] and scope == 'unreviewed'):
        return None
    return f"{module['id']}: review scope is {scope}; not a complete review"


def navigation_note(scope, has_sources):
    """Render the status slot independently of module links and source statistics."""
    note = REVIEW_NOTES.get(scope, REVIEW_NOTES['unreviewed'])
    if not has_sources:
        note = (note + '\n\n' if scope == 'sampled' else '') + NO_SOURCES
    return STATUS_LABEL + note


def navigation_content(root, module, by_id, root_id, files):
    import os
    from urllib.parse import quote
    from scanpolicy import counts
    mid = module['id']
    path = safe_path(root, module['document'])
    neighbors = module.get('children', []) + ([module['parent']] if module.get('parent') else [])
    links = []
    for neighbor in neighbors:
        relative = os.path.relpath(safe_path(root, by_id[neighbor]['document']), path.parent).replace(os.sep, '/')
        links.append(f'- [{neighbor}]({quote(relative, safe="/")})')
    summary = counts(files[p] for p in module.get('files', []) if p in files)
    rows = '\n'.join(f'| {category} | {stats["file_count"]} | {stats["symbol_count"]} |' for category, stats in summary.items())
    review = module.get('review', {})
    scope = review.get('scope', 'unreviewed')
    note = navigation_note(scope, bool(module['files']))
    heading = ROOT_HEADING if mid == root_id else MODULE_HEADING
    content = f'{heading}\n\n{note}\n\n' + ('\n'.join(links) or '无父子模块导航。')
    content += '\n\n| ' + ' | '.join(STATS_COLUMNS) + ' |\n| --- | --- | --- |\n' + rows
    return content


# Read-only compatibility checks for historical guides.
STATUS_FIELD = re.compile(r'(?:审阅|审查|阅读|复核)(?:状态|范围|进度)|review (?:status|scope|progress)', re.I)
SCOPE_LABEL = re.compile(r'(?:抽样|完整|全量)审阅|(?:sampled|partial|full|complete) review', re.I)


def has_review_field(prose, tables, span):
    """Find dedicated module status fields, leaving business and historical prose alone."""
    from explanation import notice_scopes, review_text
    from markdownlinks import LIST_ITEM, visible_text
    start, end = span
    review_columns = set()
    for raw in prose[start:end].splitlines(keepends=True):
        layout = tables.get(start)
        start += len(raw)
        fields = [raw[a:b] for a, b in layout.cells] if layout else [raw]
        if not layout or layout.kind == 'header':
            review_columns.clear()
        for index, field in enumerate(fields):
            value = visible_text(field).lstrip(' >\t')
            if item := LIST_ITEM.match(value):
                value = re.sub(r'^\[[ xX]\]\s*', '', value[item.end():])
            value = review_text(value).strip(' \t\r\n#>~+-')
            label = re.split('[:：]', value, maxsplit=1)[0].strip()
            # Business workflows can have their own review status column.
            # A header alone cannot establish a module review declaration.
            if layout and layout.kind == 'header' and label == value and STATUS_FIELD.fullmatch(label):
                review_columns.add(index)
                continue
            if layout and layout.kind == 'body' and index in review_columns and any(
                    notice_scopes(field, review_field=True)):
                return True
            # A display name such as “审阅状态” in a feature row is not a field.
            keyed = label != value or not layout or index == 0
            if (keyed and STATUS_FIELD.fullmatch(label)) or value in REVIEW_NOTES.values():
                return True
            if label != value and SCOPE_LABEL.fullmatch(label):
                return True
    return False


def navigation_matches(prose, span, tables, scope, has_sources, *, legacy=False):
    """Require the generated declaration in its own visible slot after the heading."""
    from explanation import review_scopes, review_text
    from markdownlinks import visible_text
    start, end = span
    def fields():
        offset = start
        for line in prose[start:end].splitlines(keepends=True):
            offset += len(line)
            if line.strip():
                yield review_text(visible_text(line)).strip(), offset

    lines = fields()
    heading, _ = next(lines, (None, end))
    if heading not in (ROOT_HEADING, MODULE_HEADING):
        return False
    field, offset = next(lines, (None, end))
    expected, *extra = navigation_note(scope, has_sources).split('\n\n')
    if legacy and not has_sources and scope == 'sampled' and field == NO_SOURCES:
        # Older generators replaced the entire note on overview nodes.
        # Their authored text must still disclose the sampled review.
        if 'sampled' not in review_scopes(prose, tables=tables, stats_columns=STATS_COLUMNS):
            return False
    else:
        if field != expected and not (legacy and field == expected.removeprefix(STATUS_LABEL)):
            return False
        for note in extra:
            field, offset = next(lines, (None, end))
            if field != note:
                return False
    if not legacy and has_review_field(prose, tables, (offset, end)):
        return False
    # Additional visible declarations cannot contradict the fixed slot.
    return all(other == scope for other in review_scopes(
        prose, tables=tables, span=(offset, end), stats_columns=STATS_COLUMNS))


def freshness(root, module, files, *, texts=None):
    review = module.get('review', {})
    recorded = review.get('source_hashes', {})
    owned = set(module.get('files', []))
    errors = []
    # An empty overview is valid only if its previous snapshot is empty too.
    if set(recorded) != owned:
        errors.append(f"{module['id']}: review snapshot missing or ownership changed; reread and record-review")
    for path in sorted(owned & set(recorded)):
        try:
            actual = digest(project_bytes(root, safe_path(root, path), texts))
            if recorded[path] != actual:
                errors.append(f"{module['id']}: review stale source: {path}; reread and record-review")
            indexed = files.get(path, {}).get('content_hash')
            if indexed and indexed != actual:
                errors.append(f"{module['id']}: review source index stale: {path}; reanalyze")
        except (OSError, ValueError) as exc:
            errors.append(f"{module['id']}: review source unavailable: {path}: {exc}")
    return errors


def record(root, mapping, reports, module_ids):
    require(mapping_errors(mapping))
    root = Path(root).resolve()
    if Path(mapping['root']).resolve() != root:
        raise ValueError('module map root mismatch')
    if mapping.get('scope') != reports[0].get('scope'):
        raise ValueError('module map scope stale; reconcile ownership first')
    output = copy.deepcopy(mapping)
    by_id = {m['id']: m for m in output['modules']}
    if len(by_id) != len(output['modules']): raise ValueError('duplicate module id')
    files = file_map(reports)
    for mid in module_ids:
        if mid not in by_id: raise ValueError(f'unknown module to record: {mid}')
        module = by_id[mid]
        review = module.get('review', {})
        if review.get('scope') not in ('sampled', 'complete'):
            raise ValueError(f'{mid}: declare sampled/complete reading scope before record-review')
        dispositions = review.get('reviewed_files', []) + [entry['path'] for entry in review.get('exclusions', [])]
        if not set(dispositions) <= set(module['files']):
            raise ValueError(f'{mid}: review disposition refers to unowned source')
        hashes = {}
        for path in module['files']:
            if path not in files: raise ValueError(f'{mid}: source absent from reports: {path}')
            actual = digest(safe_path(root, path).read_bytes())
            if files[path].get('content_hash') and actual != files[path]['content_hash']:
                raise ValueError(f'{mid}: source index stale: {path}; reanalyze before recording')
            hashes[path] = actual
        review['source_hashes'] = hashes
        review['recorded_at'] = datetime.now(timezone.utc).isoformat()
        module['review'] = review
    # No scope, capability, evidence status or test outcome is promoted here.
    return output
