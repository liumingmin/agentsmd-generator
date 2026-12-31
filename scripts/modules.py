#!/usr/bin/env python3
"""Plan hierarchical module candidates; check source ownership, review and navigation."""
import argparse
from pathlib import Path
from urllib.parse import unquote, urlsplit
import re
from artifacts import document_text, file_map, ledger_path, load_reports, read_json, write_json, safe_path
from scanpolicy import SOURCE_EXTS, counts, digest
from claimids import ASPECTS, assignment_errors
from reviewstate import TEST_STATUSES, complete_scope_error


def is_source(path, metadata):
    return 'source' in metadata.get('categories', []) or Path(path).suffix.lower() in SOURCE_EXTS


def source_files(reports):
    return {p: f for p, f in file_map(reports).items() if is_source(p, f)}


def plan(root, reports, max_files=64, max_symbols=500):
    if max_files < 1 or max_symbols < 1:
        raise ValueError('module budgets must be positive')
    files = source_files(reports)
    modules = []
    unindexed = sorted(p for p, f in files.items() if 'symbols' not in f)

    def add(directory, members, parent=None):
        direct, groups = [], {}
        for path in members:
            remaining = Path(path).relative_to(directory).parts if directory != '.' else Path(path).parts
            if len(remaining) == 1:
                direct.append(path)
            else:
                child = (Path(directory) / remaining[0]).as_posix()
                groups.setdefault(child, []).append(path)
        measured = [files[p] for p in members if not files[p].get('generated')]
        oversized = len(measured) > max_files or sum(len(f.get('symbols') or []) for f in measured) > max_symbols
        split = bool(groups) and (directory == '.' or oversized)
        owned = sorted(direct if split else members)
        # Root + literal directory identity avoids slug collisions and remains editable.
        document = 'AGENTS.md'
        if directory != '.':
            document = f"AGENTS.{re.sub(r'[^A-Za-z0-9_-]+', '-', directory).strip('-') or 'module'}-{digest(directory)[:8]}.md"
        module = {'id': directory, 'parent': parent, 'document': document,
                  'children': sorted(groups) if split else [], 'files': owned,
                  'stats': counts(files[p] for p in owned),
                  'oversized': oversized, 'needs_manual_split': oversized and not split,
                  'review': {'scope': 'unreviewed', 'reviewed_files': [], 'exclusions': [],
                             'source_hashes': {}, 'capabilities': [], 'entrypoint': [], 'implementation': [],
                             'test': {'status': 'not_reviewed', 'reason': ''}}}
        modules.append(module)
        if split:
            for child, paths in sorted(groups.items()):
                add(child, paths, directory)
    add('.', sorted(files))
    return {'schema_version': 2, 'root': str(Path(root).resolve()), 'status': 'candidate',
            'scope': reports[0].get('scope'), 'root_module': '.',
            'delivery': {'mode': 'draft', 'scope_confirmed': False},
            'budgets': {'max_files': max_files, 'max_symbols': max_symbols},
            'source_count': len(files), 'modules': modules,
            'index_coverage': {'source_count': len(files), 'indexed_count': len(files) - len(unindexed),
                               'unindexed_files': unindexed},
            'limitations': ['Directory boundaries are candidates; review against actual responsibilities.',
                            'Ownership coverage does not mean source reading or test coverage.']}


def linked_documents(root, document, text=None, *, parsed_links=None, documents=None):
    from markdownlinks import links
    if text is None:
        text = safe_path(root, document).read_text(encoding='utf-8')
    result = set()
    for link in (links(text) if parsed_links is None else parsed_links):
        if link.image: continue
        parsed = urlsplit(link.target)
        if not parsed.scheme and not parsed.netloc and parsed.path:
            target = (safe_path(root, document).parent / unquote(parsed.path)).resolve()
            if target.is_relative_to(root):
                relative = target.relative_to(root).as_posix()
                result.add((documents.get(relative) if documents else None) or relative)
    return result


def document_sections(module, root_id, text, confirmed_ids, *, root=None, strict=False, claims=None, partial=False,
                      legacy=False):
    """Use the same capability registry and claim bindings before and after relocation."""
    from completeness import section_errors
    from strict_features import needs_features, sources
    review = module.get('review', {})
    capabilities = review.get('capabilities', [])
    table = None
    if strict and needs_features(module):
        table = dict(root=root, document=module['document'], partial=partial, legacy=legacy,
                     allowed=sources(module, claims or {}))
    if partial and legacy and table is None:
        return []
    issues = section_errors(text, module['id'] == root_id, confirmed_ids, capabilities, strict_table=table,
                            strict_v2=strict and not legacy, sampled=partial and not legacy, test_record=review.get('test'))
    return [f'{module["id"]}: {message}' for message in issues]


def review_status_errors(content, scope, *, complete, delivery, has_sources=True, legacy=False):
    """Check the visible review notice against the map, including stale generated notes."""
    if legacy and not complete and scope != 'sampled' and delivery != 'sampled':
        return []
    from completeness import unfinished_visible
    from explanation import has_sampled_status, with_measurements
    from guidepaths import GUIDE_NAME
    from markdownlinks import LIST_ITEM, blank, document_links, parse_document, visible_status
    from reviewstate import has_review_field, navigation_matches
    tables, code = {}, {}
    parsed = parse_document(content, tables=tables, code_spans=code)
    visible = parsed.visible
    errors = unfinished_visible(parsed.with_markers(visible)) if complete else []
    span = parsed.managed_span('draft-navigation')
    if not legacy and not span:
        message = 'missing managed draft-navigation; rerun draft.py with the current module map'
        if scope == 'sampled':
            message = 'sampled review must be visible in generated navigation; ' + message
        return errors + [message]
    if not span and scope != 'sampled':
        return errors
    links = document_links(content, parsed)
    # A neighbouring module may itself be called "sampled". Only standalone
    # guide links in lists are navigation. Keep labels in authored fields.
    status = list(visible_status(links, with_measurements(visible, content, code)))
    for link in links:
        start = content.rfind('\n', 0, link.start) + 1
        if not LIST_ITEM.fullmatch(content[start:link.start]):
            continue
        end = content.find('\n', link.end)
        if content[link.end:end if end >= 0 else None].strip():
            continue
        target = urlsplit(link.target)
        if not target.scheme and not target.netloc and GUIDE_NAME.fullmatch(Path(unquote(target.path)).name):
            blank(status, link.start, link.end)
    status = ''.join(status)
    if not legacy and any(has_review_field(status, tables, region)
                          for region in ((0, span[0]), (span[1], len(content)))):
        errors.append('review status outside generated navigation; keep review.scope in the module map only')
    if span and (not legacy or complete or delivery == 'sampled'):
        if not navigation_matches(status, span, tables, scope, has_sources, legacy=legacy):
            errors.append('generated review status is stale; rerun draft.py with the current module map')
    elif scope == 'sampled' and not has_sampled_status(status, tables=tables):
        errors.append('sampled review must be visible in document')
    return errors


_PAIRED_LEDGER = object()


def delivery_errors(delivery, *, require_reviewed=False):
    """Check the same declared boundaries before verification and promotion."""
    mode = delivery.get('mode')
    if require_reviewed and mode != 'complete':
        return ['complete delivery requires confirmed module boundaries and delivery.mode=complete']
    if mode in ('sampled', 'complete') and delivery.get('scope_confirmed') is not True:
        return [f'confirm module boundaries before {mode} delivery (delivery.scope_confirmed=true)']
    return []


def check(root, mapping, reports, documents=True, require_reviewed=False, confirmed_ids=None, ledger=_PAIRED_LEDGER,
          *, include_evidence=False, texts=None):
    from schemas import mapping_structure_errors
    errors, warnings = mapping_structure_errors(mapping), []
    if errors: return errors, warnings
    errors.extend(assignment_errors(mapping))
    from guidepaths import BatchPaths, validate_targets
    try:
        validate_targets(root, [m['document'] for m in mapping['modules']])
    except ValueError as exc:
        return [str(exc)], []
    root = Path(root).resolve()
    if Path(mapping.get('root', '')).resolve() != root:
        errors.append('module map root mismatch')
    if mapping.get('scope') != reports[0].get('scope'):
        errors.append('module map scope is stale; reconcile source ownership')
    from strict_features import strict_map, needs_features, FORMAT, PREVIOUS_FORMAT
    strict = strict_map(mapping)
    from reviewblocks import ReviewDocument, final_targets, section_errors
    from reviewstate import navigation_content
    structured = mapping.get('guide_format') == FORMAT
    targets = final_targets(mapping, root) if structured else None
    current_format = structured or mapping.get('guide_format') == PREVIOUS_FORMAT
    delivery = mapping.get('delivery', {})
    # Apply the declared delivery to overviews too, even without --require-reviewed.
    if documents and current_format and delivery.get('mode') == 'complete':
        require_reviewed = True
    errors.extend(delivery_errors(delivery, require_reviewed=require_reviewed))
    sources = source_files(reports)
    unindexed = sorted(p for p, f in sources.items() if 'symbols' not in f)
    if unindexed:
        warnings.append(f'{len(unindexed)} source files have no syntax index; review parser diagnostics/unsupported languages')
    if mapping.get('source_count', len(sources)) != len(sources):
        errors.append('module map source_count is stale')
    modules = mapping.get('modules', [])
    ids = [m['id'] for m in modules]
    docs = [m['document'] for m in modules]
    document_paths = BatchPaths(root, {doc: doc for doc in docs})
    if len(set(ids)) != len(ids) or len(set(docs)) != len(docs):
        errors.append('duplicate module id or document')
    by_id = {m['id']: m for m in modules}
    owners = {}
    root_id = mapping.get('root_module')
    if root_id not in by_id or by_id[root_id].get('parent') is not None:
        errors.append('invalid root module')
    if documents and 'preview' in mapping and not structured:
        errors.append(f'legacy preview: rebuild {FORMAT} from the final map with --new-preview and an empty --out-dir')
    # Standalone module checks use the selected map's own ledger. An explicit
    # missing ledger from verify must never fall back to a different session.
    if ledger is _PAIRED_LEDGER:
        ledger = None
        if documents and strict:
            try:
                path = ledger_path(root, mapping)
                if path.exists():
                    ledger = read_json(path)
            except (OSError, ValueError) as exc:
                return errors + [str(exc)], warnings
    if ledger is not None:
        from schemas import ledger_errors
        if issues := ledger_errors(ledger):
            return errors + issues, warnings
    if documents and strict and ledger is None and (require_reviewed or delivery.get('mode') in ('complete', 'sampled')):
        errors.append('required evidence ledger missing')
    check_claims = current_format and (require_reviewed or delivery.get('mode') == 'sampled'
                                       or any(m.get('review', {}).get('scope') == 'complete' for m in modules))
    eligibility, review_documents = {}, {}
    # Standalone module checks need the same proofs as verify and promotion.
    # Keep the old global ID filter only for the legacy compatibility reader.
    if documents and ledger is not None and (check_claims or include_evidence):
        import evidence
        issues, notes = evidence.check(root, ledger, mapping, reports, require_modules=require_reviewed,
                                       eligibility=eligibility if current_format else None, texts=texts,
                                       review_documents=review_documents)
        errors.extend(issues)
        warnings.extend(notes)
        if not current_format and confirmed_ids is None:
            confirmed_ids = evidence.confirmed_ids(ledger)
    claims = {c['id']: c for c in ledger['claims']} if ledger is not None else None
    test_inputs = None
    for module in modules:
        mid = module['id']
        parent = module.get('parent')
        if mid != root_id and (parent not in by_id or mid not in by_id[parent].get('children', [])):
            errors.append(f'{mid}: missing reciprocal parent link')
        visited, current = set(), mid
        while current in by_id and current != root_id:
            if current in visited:
                errors.append(f'{mid}: hierarchy cycle'); break
            visited.add(current)
            current = by_id[current].get('parent')
        for child in module.get('children', []):
            if child not in by_id or by_id[child].get('parent') != mid:
                errors.append(f'{mid}: invalid child {child}')
        for path in module.get('files', []):
            owners.setdefault(path, []).append(mid)
            if path not in sources:
                errors.append(f'{mid}: unknown/non-source owned file {path}')
        if module.get('needs_manual_split'):
            warnings.append(f'{mid}: exceeds budget without directory split; group by verified responsibility')
        review = module.get('review', {})
        for path in sorted(set(review.get('supporting_entrypoints', {})) - set(review.get('entrypoint', []))):
            errors.append(f'{mid}: supporting_entrypoints path is not a registered entrypoint: {path}')
        missing = []
        scope = review.get('scope', 'unreviewed')
        if scope not in ('unreviewed', 'sampled', 'complete'):
            errors.append(f'{mid}: invalid review.scope')
        if (require_reviewed or module['files']) and (issue := complete_scope_error(module)):
            (errors if require_reviewed else warnings).append(issue)
        complete = require_reviewed or scope == 'complete'
        document = module['document']
        local_ids = confirmed_ids
        if current_format:
            checked = eligibility.get((mid, document))
            local_ids = checked.confirmed if checked else frozenset()
        # A verified local claim alone can qualify a sampled guide. Changing
        # the declared scope cannot detach it from the reading snapshot.
        frozen = structured and (bool(local_ids) or any(
            item['status'] != 'pending' for item in review.get('sections', {}).values()))
        if complete or scope == 'sampled' or frozen:
            from reviewstate import freshness
            (errors if complete or (structured and delivery.get('mode') == 'sampled') else warnings).extend(
                freshness(root, module, sources, texts=texts))
        if complete:
            reviewed = review.get('reviewed_files', [])
            exclusions = review.get('exclusions', [])
            excluded = [entry.get('path') for entry in exclusions]
            if any(not entry.get('reason', '').strip() for entry in exclusions):
                errors.append(f'{mid}: review exclusions require reasons')
            accounted = reviewed + excluded
            if len(set(accounted)) != len(accounted) or set(accounted) != set(module['files']):
                errors.append(f'{mid}: every owned source needs exactly one reviewed/excluded disposition')
            if not set(review.get('entrypoint', []) + review.get('implementation', [])) <= set(reviewed):
                errors.append(f'{mid}: entrypoint/implementation must be in reviewed_files')
        partial = strict and delivery.get('mode') == 'sampled' and not complete
        if (complete or partial) and needs_features(module, strict=strict):
            errors.extend(check_capabilities(mid, review.get('capabilities', []), partial=partial))
        for role in ('entrypoint', 'implementation'):
            refs = review.get(role, [])
            if module.get('files') and not refs:
                missing.append(role)
            for ref in refs:
                if ref not in module.get('files', []):
                    errors.append(f'{mid}: {role} review path is not owned: {ref}')
        test = review.get('test', {})
        status = test.get('status')
        if module.get('files') and status in (None, 'not_reviewed'):
            missing.append('test disposition')
        elif status not in TEST_STATUSES:
            errors.append(f'{mid}: invalid test status')
        if status not in (None, 'not_reviewed') and not test.get('reason'):
            errors.append(f'{mid}: test status needs a reason')
        if status in ('passed', 'failed'):
            execution = test.get('execution', {})
            if not execution.get('command') or not execution.get('cwd') or not execution.get('timestamp') or not isinstance(execution.get('exit_code'), int):
                errors.append(f'{mid}: test execution metadata missing')
            elif (execution['exit_code'] == 0) != (status == 'passed'):
                errors.append(f'{mid}: test result contradicts exit code')
            try:
                from teststate import snapshot, freshness as test_freshness
                if test_inputs is None: test_inputs = snapshot(root, reports, texts=texts)
                (errors if complete else warnings).extend(f'{mid}: {message}' for message in test_freshness(execution, test_inputs))
            except (OSError, ValueError) as exc:
                errors.append(f'{mid}: test inputs unavailable: {exc}')
        if missing:
            (errors if complete else warnings).append(f"{mid}: unreviewed {', '.join(missing)}")
        if documents:
            try:
                view = review_documents.get(document)
                if view is not None:
                    content = view.text
                else:
                    content = document_text(root, document, texts)
                if structured:
                    view = view or ReviewDocument(content)
                    issues = section_errors(root, root_id, module, view, claims or {}, local_ids, targets,
                                            partial=partial, complete=complete)
                    (errors if complete or partial else warnings).extend(f'{mid}: {issue}' for issue in issues)
                    expected = navigation_content(root, module, by_id, root_id, sources)
                    errors.extend(f'{mid}: {issue}' for issue in view.navigation_errors(module, expected))
                else:
                    (errors if complete or partial else warnings).extend(document_sections(
                        module, root_id, content, local_ids, root=root, strict=strict,
                        claims=claims, partial=partial, legacy=not current_format))
                    errors.extend(f'{mid}: {message}' for message in review_status_errors(
                        content, scope, complete=complete, delivery=delivery.get('mode'),
                        has_sources=bool(module['files']), legacy=not current_format))
                links = linked_documents(root, document, content, parsed_links=view.links if view else None,
                                         documents=document_paths)
                required = module.get('children', []) + ([parent] if parent in by_id else [])
                for other in required:
                    if by_id[other]['document'] not in links:
                        errors.append(f'{mid}: missing navigation link to {other}')
            except (OSError, ValueError, KeyError) as exc:
                errors.append(f'{mid}: document unavailable: {exc}')
    for path in sorted(sources):
        if path not in owners:
            errors.append(f'uncovered source: {path}')
    for path, mids in owners.items():
        if len(mids) != 1:
            errors.append(f"duplicate ownership: {path}: {', '.join(mids)}")
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings))


def check_capabilities(mid, capabilities, *, partial=False):
    errors = []
    if not capabilities and not partial:
        return [f'{mid}: complete review requires a major capability checklist']
    for capability in capabilities:
        cid = capability.get('id')
        if partial:
            # The next preview can create a claim for any pending aspect.
            if not capability.get('title'):
                errors.append(f'{mid}/{cid}: capability needs a title for claim drafts')
            continue
        if not capability.get('title') or capability.get('status') != 'reviewed':
            errors.append(f'{mid}/{cid}: capability is pending or lacks a title')
        if not capability.get('claims'):
            errors.append(f'{mid}/{cid}: capability needs primary claims')
        aspects = capability.get('aspects', {})
        for aspect in ASPECTS:
            item = aspects.get(aspect, {})
            if item.get('status') == 'covered':
                if not item.get('claims'):
                    errors.append(f'{mid}/{cid}/{aspect}: covered aspect needs claims')
            elif item.get('status') == 'not_applicable':
                if not item.get('reason', '').strip():
                    errors.append(f'{mid}/{cid}/{aspect}: not_applicable needs a reason')
            else:
                errors.append(f'{mid}/{cid}/{aspect}: unresolved capability aspect')
    return errors


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['plan', 'check', 'record-review'])
    ap.add_argument('--root', default='.')
    ap.add_argument('--report', action='append')
    ap.add_argument('--map', dest='mapping')
    ap.add_argument('--max-files', type=int, default=64)
    ap.add_argument('--max-symbols', type=int, default=500)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--no-docs', action='store_true')
    ap.add_argument('--require-reviewed', action='store_true')
    ap.add_argument('--module', action='append', help='module ID explicitly reread; repeatable for record-review')
    from diagnostics import add_arguments
    add_arguments(ap)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    path = Path(args.mapping) if args.mapping else root / '.agentsmd/modules.json'
    try:
        reports = load_reports(root, args.report)
        if args.command == 'plan':
            if path.exists() and not args.force:
                ap.error('module map exists; write candidates elsewhere or use --force')
            write_json(path, plan(root, reports, args.max_files, args.max_symbols))
            print(path)
        elif args.command == 'record-review':
            if not args.module: raise ValueError('record-review requires --module for each reread module')
            from reviewstate import record
            write_json(path, record(root, read_json(path), reports, args.module))
            print(f'Recorded source hashes for {len(set(args.module))} module(s); review scope and test status unchanged')
        else:
            errors, warnings = check(root, read_json(path), reports, not args.no_docs, args.require_reviewed)
            from diagnostics import render
            render(errors, warnings, mapping=read_json(path), options=args)
            raise SystemExit(bool(errors))
    except (OSError, ValueError, KeyError) as exc:
        from diagnostics import render
        render(getattr(exc, 'errors', [str(exc)]), [], options=args)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
