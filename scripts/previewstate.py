"""Resume one persisted preview session without rebasing it onto edited targets."""
import json
from pathlib import Path
from artifacts import check_ledger_owner, ledger_path, pin_map
from guidepaths import contained_path, guide_path, preview_directory
from guidewrites import read_bytes
from scanpolicy import digest
from schemas import mapping_errors, ledger_errors, require
from strict_features import FORMAT


PAIRED_LEDGER = object()


def generation_ledger(root, mapping, ledger, dependencies):
    """Load the selected CLI ledger, or use a caller's in-memory records."""
    if ledger is PAIRED_LEDGER:
        path = ledger_path(root, mapping)
    elif isinstance(ledger, Path):
        path = ledger
    else:
        return ledger
    if path not in dependencies:
        dependencies[path] = read_bytes(path)
    raw = dependencies[path]
    if raw is None:
        if ledger is not PAIRED_LEDGER:
            raise ValueError(f'specified preview evidence ledger missing: {path}')
        return None
    if mapping.get('guide_format') != FORMAT:
        return None  # Obsolete evidence is only a publication baseline.
    value = json.loads(raw)
    if not isinstance(value, dict) or 'root' not in value:
        raise ValueError('specified preview evidence ledger missing project root')
    return value


def layout(mapping):
    return {'root': mapping['root'], 'root_module': mapping['root_module'], 'scope': mapping.get('scope'),
            'modules': sorted(((m['id'], m.get('parent'), tuple(sorted(m.get('children', []))),
                               tuple(sorted(m['files'])), m.get('final_document', m['document']))
                              for m in mapping['modules']), key=lambda item: item[0])}


def check_preview_evidence(root, mapping, ledger, captured=None):
    """Check the input map before generation changes any document paths."""
    require(ledger_errors(ledger, draft=True))
    check_ledger_owner(root, mapping, ledger, label='preview evidence')
    if captured is None:
        return
    # Do not replace missing reviewed claims with auto-generated candidates.
    assigned = {claim['id']: claim['module'] for claim in ledger['claims']}
    for claim in captured['claims']:
        if assigned.get(claim['id']) != claim['module']:
            raise ValueError(f"{claim['id']}: preview evidence would remove or reassign an existing claim")


def prepare(root, mapping, ledger, out_dir, new_preview=False):
    directory = preview_directory(root, out_dir)
    if directory.exists() and not directory.is_dir(): raise ValueError('preview output must be a directory')
    occupied = directory.exists() and any(p.is_file() or p.is_symlink() for p in directory.rglob('*'))
    paths = [contained_path(root, (directory / name).relative_to(root).as_posix())
             for name in ('modules.draft.json', 'evidence.draft.json')]
    if new_preview or not paths[0].exists():
        if new_preview and 'preview' in mapping:
            raise ValueError('--new-preview requires a final module map')
        if new_preview and occupied:
            raise ValueError('new preview requires an empty --out-dir; existing sessions are never reset')
        if 'preview' in mapping or occupied:
            raise ValueError('preview session metadata missing; preserve existing files and use a new empty --out-dir')
        # Creation must still see both session files absent under the batch lock.
        dependencies = dict.fromkeys(paths)
        if mapping.get('guide_format') == FORMAT:
            # Reusing formal prose and decisions needs a matching formal map.
            # An initial plan can precede the first publication.
            pin_map(root, mapping, dependencies, allow_missing=True)
        ledger = generation_ledger(root, mapping, ledger, dependencies)
        if mapping.get('guide_format') == FORMAT and ledger is not None:
            check_preview_evidence(root, mapping, ledger)
        return mapping, ledger, dependencies
    if not paths[1].exists(): raise ValueError('preview evidence metadata missing; recover or reconcile the existing session')
    dependencies = {p: p.read_bytes() for p in paths}
    saved, captured = [json.loads(dependencies[p]) for p in paths]
    require(mapping_errors(saved) + ledger_errors(captured))
    if 'preview' not in saved or saved['preview']['directory'] != out_dir:
        raise ValueError('legacy or mismatched preview session; preserve it and use a new empty --out-dir')
    if saved.get('guide_format') != FORMAT or ('preview' in mapping and mapping.get('guide_format') != FORMAT):
        raise ValueError(f'legacy preview preserved; rebuild {FORMAT} from the final map with '
                         '--new-preview --out-dir .agentsmd/drafts/next-review')
    if layout(mapping) != layout(saved):
        raise ValueError('preview layout/scope changed; reconcile the preview map or create a new session in an empty --out-dir')
    check_ledger_owner(root, saved, captured, label='preview evidence')
    if 'preview' in mapping:
        baseline = lambda value: (value['preview'], {m['id']: (m.get('final_document'), m.get('final_document_hash')) for m in value['modules']})
        if baseline(mapping) != baseline(saved):
            raise ValueError('preview baseline changed; existing session baselines must be preserved')
        if mapping != saved:
            raise ValueError(f'select the current preview map at {paths[0]}; reconcile changes before retrying')
        if ledger is None or ledger is PAIRED_LEDGER:
            ledger = captured
        else:
            ledger = generation_ledger(root, mapping, ledger, dependencies)
            check_preview_evidence(root, mapping, ledger, captured)
    else:
        # The ordinary CLI reads the final map, but the preview owns its records.
        if isinstance(ledger, Path):
            raise ValueError('existing preview owns its ledger; use --map <preview map> when supplying an explicit --ledger')
        mapping, ledger = saved, captured
    return mapping, ledger, dependencies


def set_targets(root, output, out_dir):
    """Freeze final paths and hashes once, before assigning the new preview version."""
    if 'preview' not in output:
        hashes = {}
        for name in ('modules.json', 'evidence.json'):
            target = contained_path(root, '.agentsmd/' + name)
            hashes[name] = digest(target.read_bytes()) if target.exists() else None
        output['preview'] = {'directory': out_dir, 'artifact_hashes': hashes}
    output['preview']['directory'] = out_dir
    for module in output['modules']:
        final = module.get('final_document', module['document'])
        final_path = guide_path(root, final)
        if Path(final).parts[0] == '.agentsmd':
            raise ValueError('legacy preview lacks final target; regenerate from the reviewed final module map')
        if 'final_document' not in module:
            module['final_document'] = final
            module['final_document_hash'] = digest(final_path.read_bytes()) if final_path.exists() else None
        module['document'] = (Path(out_dir) / final).as_posix()

    # A first, unpublished plan may supply manual evidence hints. Existing
    # guides crossing a format boundary must derive fresh ranges from source.
    first_plan = ('guide_format' not in output and output['preview']['artifact_hashes']['evidence.json'] is None
                  and all(m['final_document_hash'] is None for m in output['modules']))
    if output.get('guide_format') != FORMAT:
        for module in output['modules']:
            module.get('review', {}).pop('sections', None)
            if first_plan:
                continue
            for cap in module.get('review', {}).get('capabilities', []):
                for item in cap.get('aspects', {}).values():
                    item.pop('evidence', None)
    output['guide_format'] = FORMAT
