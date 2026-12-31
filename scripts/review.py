#!/usr/bin/env python3
"""Explicitly confirm selected strict-v3 sections against the current preview."""
import argparse
import copy
import json
from pathlib import Path

from artifacts import file_map, ledger_path, load_reports, require_current_analysis
from guidepaths import guide_path, preview_directory
from guidewrites import apply, check_pending, json_bytes
from reviewblocks import KEYS, ReviewDocument, check_table, decision, final_targets, required_keys
from reviewstate import freshness
from schemas import mapping_errors, require
from strict_features import FORMAT, needs_features


def section_options(sections, keys, ids, reason, clear_claims, applicable):
    """A refresh inherits each section's own bindings and applicability."""
    if not keys or len(set(keys)) != len(keys):
        raise ValueError('select distinct sections')
    if len(keys) > 1 and (ids or reason is not None or clear_claims or applicable):
        raise ValueError('claim and applicability changes require one section')
    if reason is not None and applicable:
        raise ValueError('--applicable and --not-applicable are mutually exclusive')
    if len(set(ids)) != len(ids):
        raise ValueError('section claims must be unique verified local confirmed claims')
    options = {}
    for key in keys:
        previous = sections.get(key, {})
        retained = () if clear_claims else previous.get('claims', ())
        previous_reason = previous.get('reason') if previous.get('status') == 'not_applicable' else None
        if reason is not None and retained:
            raise ValueError(f'{key}: use --clear-claims to remove bindings before marking not applicable')
        if previous_reason is not None and ids and not applicable:
            raise ValueError(f'{key}: use --applicable to restore this section before binding claims')
        effective_reason = reason if applicable or reason is not None else previous_reason
        options[key] = (sorted(set(retained).union(ids)), effective_reason)
    return options


def confirm_sections(root, mapping, reports, mid, keys, *, ids=(), reason=None, ledger=None, text=None,
                     clear_claims=False, applicable=False, dependencies=None):
    """Return an updated copy only if every requested decision can be made."""
    require(mapping_errors(mapping))
    root = Path(root).resolve()
    if mapping.get('guide_format') != FORMAT:
        raise ValueError(f'rebuild a {FORMAT} preview before confirming sections')
    if Path(mapping['root']).resolve() != root or mapping.get('scope') != reports[0].get('scope'):
        raise ValueError('module map root or scope mismatch')
    output = copy.deepcopy(mapping)
    matches = [m for m in output['modules'] if m['id'] == mid]
    if len(matches) != 1:
        raise ValueError(f'unknown or duplicate module: {mid}')
    module, = matches
    if not set(keys) <= set(required_keys(module, output['root_module'])):
        raise ValueError(f'{mid}: invalid section selection {keys}')
    sections = module.setdefault('review', {}).setdefault('sections', {})
    options = section_options(sections, keys, ids, reason, clear_claims, applicable)
    require(freshness(root, module, file_map(reports)))
    document = module['document']
    if text is None:
        text = guide_path(root, document).read_text(encoding='utf-8')
    view = ReviewDocument(text)
    claims, verified = {}, frozenset()
    behavior = 'behavior' in keys and needs_features(module)
    if behavior or any(bound for bound, _ in options.values()):
        import evidence
        if ledger is None and dependencies is not None:
            ep = ledger_path(root, mapping)
            dependencies[ep] = ep.read_bytes()
            ledger = json.loads(dependencies[ep])
        if ledger is None:
            raise ValueError('required evidence ledger missing')
        checked = {}
        errors, _ = evidence.check(root, ledger, mapping, reports, eligibility=checked,
                                   require_modules=mapping.get('delivery', {}).get('mode') == 'complete')
        require(errors)
        claims = {c['id']: c for c in ledger['claims']}
        verified = checked[mid, document].confirmed
    if behavior:
        partial = mapping.get('delivery', {}).get('mode') != 'complete' and module.get('review', {}).get('scope') != 'complete'
        table = check_table(view, root, module, claims, verified, partial)
        require(table.errors)
        if not table.descriptions:
            raise ValueError('behavior: cannot confirm an empty feature table')
    targets = final_targets(output, root)
    for key, (bound, why) in options.items():
        sections[key] = decision(view, module, key, claims, verified, targets, ids=bound, reason=why)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['confirm-section'])
    parser.add_argument('--root', default='.')
    parser.add_argument('--map', dest='mapping', help='default .agentsmd/drafts/modules.draft.json')
    parser.add_argument('--report', action='append')
    parser.add_argument('--module', required=True)
    parser.add_argument('--section', action='append', required=True, choices=KEYS)
    parser.add_argument('--claim', action='append', default=[], help='add a verified local claim ID, repeatable')
    parser.add_argument('--clear-claims', action='store_true', help='clear existing bindings before adding --claim IDs')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--not-applicable', metavar='REASON')
    mode.add_argument('--applicable', action='store_true', help='reopen and confirm a previously inapplicable section')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    path = Path(args.mapping) if args.mapping else root / '.agentsmd/drafts/modules.draft.json'
    path = path.parent.resolve() / path.name
    try:
        check_pending(root)
        original = path.read_bytes()
        mapping = json.loads(original)
        require(mapping_errors(mapping))
        expected = (preview_directory(root, mapping['preview']['directory']) / 'modules.draft.json'
                    if 'preview' in mapping else root / '.agentsmd/modules.json')
        if path != expected:
            raise ValueError(f'select the matching module map at {expected}')
        reports = load_reports(root, args.report)
        require_current_analysis(root, reports, 'section confirmation')
        module = next((m for m in mapping['modules'] if m['id'] == args.module), None)
        if not module:
            raise ValueError(f'unknown module: {args.module}')
        doc = guide_path(root, module['document'])
        dependencies = {doc: doc.read_bytes()}
        updated = confirm_sections(root, mapping, reports, args.module, args.section, ids=args.claim,
                                   reason=args.not_applicable, clear_claims=args.clear_claims,
                                   applicable=args.applicable, dependencies=dependencies,
                                   text=dependencies[doc].decode('utf-8'))
        relative = path.relative_to(root).as_posix()
        apply(root, {relative: json_bytes(updated)}, {relative: original}, dependencies=dependencies)
        print(f"Recorded {args.module}: {', '.join(args.section)}")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
