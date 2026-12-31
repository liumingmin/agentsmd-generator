"""Publish preview text and evidence together, without refreshing source proofs."""
import copy
from pathlib import Path
from artifacts import (CheckedFiles, ledger_path, pin_artifact, pin_map, report_items,
                       require_current_analysis, require_current_selection, safe_path)
from draft import relocate_links
from guidepaths import BatchPaths, contained_path, preview_directory, validate_targets
from guidewrites import apply, check_pending, json_bytes
import modules
from reviewblocks import ReviewDocument
from scanpolicy import digest
from schemas import mapping_errors, ledger_errors, reproducible_scope_errors, require


def promote(root, mapping, ledger, reports, inputs=None, after_replace=None, delivery='complete'):
    root = Path(root).resolve()
    require(mapping_errors(mapping) + ledger_errors(ledger))
    if delivery not in ('complete', 'sampled'):
        raise ValueError('promotion delivery must be complete or explicitly sampled')
    if mapping.get('delivery', {}).get('mode') != delivery:
        raise ValueError(f'promotion requires delivery.mode={delivery}; finish module reading and evidence for complete delivery; '
                         'use --delivery sampled only for an explicitly requested partial delivery')
    check_pending(root)
    if Path(mapping['root']).resolve() != root: raise ValueError('module map root mismatch')
    require(modules.delivery_errors(mapping['delivery']))
    if 'preview' not in mapping:
        raise ValueError('preview lacks final target/baseline metadata; regenerate from the reviewed final module map')
    from strict_features import FORMAT
    if mapping.get('guide_format') != FORMAT:
        raise ValueError(f'legacy preview: rebuild {FORMAT} from the final map with --new-preview')
    # The shared map validation already required the exact document layout.
    preview_directory(root, mapping['preview']['directory'])
    validate_targets(root, [m['document'] for m in mapping['modules']])
    validate_targets(root, [m['final_document'] for m in mapping['modules']])
    source_bytes = {m['document']: safe_path(root, m['document']).read_bytes() for m in mapping['modules']}
    checked = CheckedFiles(root)
    preview = checked.batch(source_bytes)
    require_current_analysis(root, reports, 'promotion', texts=preview)
    # Check captured prose/citations/live source before changing any link or hash.
    complete = delivery == 'complete'
    errors, _ = modules.check(root, mapping, reports, require_reviewed=complete, ledger=ledger,
                              include_evidence=True, texts=preview)
    if complete:
        for i, report in enumerate(reports):
            errors.extend(reproducible_scope_errors(report.get('scope'), f'reports[{i}].scope'))
    require(errors)
    from verify import validate
    named_reports = report_items(root, reports)
    errs, _, _ = validate(root, named_reports, list(source_bytes), check_sections=False, structured=True, texts=preview)
    errors.extend(errs)
    require(errors)
    source_to_final = {m['document']: m['final_document'] for m in mapping['modules']}
    relocation = BatchPaths(root, source_to_final)
    output, captured = copy.deepcopy(mapping), copy.deepcopy(ledger)
    baseline = {m['final_document']: m['final_document_hash'] for m in mapping['modules']}
    baseline.update({'.agentsmd/' + name: hashed for name, hashed in mapping['preview']['artifact_hashes'].items()
                     if name in ('modules.json', 'evidence.json')})
    dependencies = dict(inputs or {})
    writes, parsed = {}, {}
    for module in output['modules']:
        source, final = module['document'], module['final_document']
        source_path = safe_path(root, source)
        original = source_bytes[source]
        if source_path.read_bytes() != original: raise ValueError(f'preview input changed: {source}; rerun promotion')
        dependencies[source_path] = original
        # Keep the author's line endings on disk. Validate the same logical
        # text that capture and verify will read after publication.
        relocated = relocate_links(root, original.decode('utf-8'), source, final, relocation)
        writes[final] = relocated.encode('utf-8')
        module['document'] = final
        parsed[final] = ReviewDocument(relocated).claim_statements()
        del module['final_document'], module['final_document_hash']
    del output['preview']
    for claim in captured['claims']:
        final = source_to_final[claim['document']]
        if claim['id'] not in parsed[final]:
            raise ValueError(f"{final}: missing relocated claim {claim['id']}")
        statement = parsed[final][claim['id']]
        claim['document'], claim['statement'], claim['statement_hash'] = final, statement, digest(statement)
        # Source/snippet/symbol hashes, claim status and review/test records stay intact.
    # Freeze the entire batch before checking it. Evidence and line anchors can
    # also point to another guide or to one of the two JSON artifacts.
    writes['.agentsmd/modules.json'] = json_bytes(output)
    writes['.agentsmd/evidence.json'] = json_bytes(captured)
    proposed = checked.batch(writes)
    errors, _ = modules.check(root, output, reports, require_reviewed=complete, ledger=captured,
                              include_evidence=True, texts=proposed)
    require(errors)
    errors, _, _ = validate(root, named_reports, list(source_to_final.values()), texts=proposed,
                            check_sections=False, structured=True)
    require(errors)
    # A valid older confirmation may have been withdrawn in this session.
    pin_map(root, mapping, dependencies)
    pin_artifact(ledger_path(root, mapping), ledger, dependencies, ledger_errors, 'preview evidence')
    originals = {}
    for relative, desired in writes.items():
        path = contained_path(root, relative)
        actual = path.read_bytes() if path.exists() else None
        if (digest(actual) if actual is not None else None) != baseline[relative] and actual != desired:
            raise ValueError(f'promotion target changed since preview: {relative}; reconcile changes before regenerating the baseline')
        originals[relative] = actual

    def recheck():
        # A newly selected file has no previous content fingerprint.
        require_current_selection(root, reports, 'promotion')
        checked.recheck()

    apply(root, writes, originals, after_replace=after_replace, dependencies=dependencies, before_replace=recheck)
    return output, captured
