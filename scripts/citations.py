"""Visible source citations shared by writing and evidence validation."""
from pathlib import Path
import re
from urllib.parse import quote, urlsplit
from artifacts import safe_path
import markdownlinks

LABEL = re.compile(r'(.+):L(\d+)(?:-L(\d+))?')
REF_PAT = re.compile(r'\[([^\]\n]+):L(\d+)(?:-L(\d+))?\]')


def unlinked_citations(prose):
    # Check each occurrence. A linked copy elsewhere cannot fix an unlinked one.
    return (m for m in REF_PAT.finditer(prose) if not markdownlinks.escaped(prose, m.start()))


def valid_anchors(start, end):
    return {f'L{start}-L{end}'} | ({f'L{start}'} if start == end else set())


def citation(root, document, ref):
    import os
    path = safe_path(root, ref['path'])
    target = os.path.relpath(path, safe_path(root, document).parent).replace(os.sep, '/')
    start, end = ref['line'], ref.get('end_line', ref['line'])
    anchor = f'L{start}' + (f'-L{end}' if end != start else '')
    return f"[{ref['path']}:{anchor}]({quote(target, safe='/')}#{anchor})"


def validate_citations(root, document, statement, refs, document_text=None, *, confirmed=False, names=None,
                       expected_capability=None):
    from feature_entries import document_prose
    references = markdownlinks.references(document_text) if document_text is not None else None
    view = document_prose(statement, names, references)
    return validate_visible_citations(root, document, view.links, view.named, refs,
                                      confirmed=confirmed, names=names, tables=view.tables,
                                      expected_capability=expected_capability, declarations=view.declarations)


def validate_visible_citations(root, document, links, prose, refs, *, confirmed=False, names=None, tables=None,
                               expected_capability=None, declarations=(), structured=False, citation_text=None):
    from verify import local_link_target
    from scanpolicy import SOURCE_EXTS
    root = Path(root).resolve()
    expected = {(r['path'], r['line'], r.get('end_line', r['line'])) for r in refs}
    actual, errors = set(), []
    if confirmed and structured:
        from reviewblocks import has_body_text
        if not has_body_text(prose):
            errors.append('confirmed claim needs a visible explanation in addition to source citations')
    elif confirmed:
        from feature_entries import explanation_error
        issue = explanation_error(prose, names, tables=tables, expected_capability=expected_capability,
                                  declarations=declarations)
        if issue:
            errors.append(issue)
    evidence_paths = {r['path'] for r in refs}
    for link in links:
        label, target = link.label, link.target
        if link.image: continue
        numbered = LABEL.fullmatch(label)
        local = local_link_target(document, target)
        if local is None:
            if numbered:
                errors.append(f'numbered source citation must be a local link: {label}')
            continue
        try:
            path = (root / local).resolve()
            relative = path.relative_to(root).as_posix()
            if numbered:
                ref, start, end = numbered.groups()
                start, end = int(start), int(end or start)
                if safe_path(root, ref) != path or ref != relative:
                    errors.append(f'citation label/target mismatch: {label}')
                if urlsplit(target.strip('<>')).fragment not in valid_anchors(start, end):
                    errors.append(f'citation line anchor missing or mismatched: {label}')
                actual.add((relative, start, end))
            elif relative in evidence_paths or path.suffix.lower() in SOURCE_EXTS:
                errors.append(f'source citation requires a path and line label: {target}')
        except ValueError as exc:
            errors.append(str(exc))
    for match in unlinked_citations(prose if citation_text is None else citation_text):
        errors.append(f'source citation requires a clickable target: {match.group(0)}')
    for path, start, end in sorted(expected - actual):
        errors.append(f'evidence missing visible citation: {path}:L{start}-L{end}')
    for path, start, end in sorted(actual - expected):
        errors.append(f'visible citation missing matching ledger evidence: {path}:L{start}-L{end}')
    return errors
