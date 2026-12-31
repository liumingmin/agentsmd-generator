"""Shared report loading and project-contained artifact paths."""
import json
from pathlib import Path
from guidepaths import BatchPaths, batch_paths
from scanpolicy import digest


class Report(dict):
    """Report data with its input path kept out of serialized analysis content."""


def report_items(root, reports):
    root, named = Path(root).resolve(), {}
    for report in reports:
        source = getattr(report, 'source', None)
        if source is None:
            # Direct scan() callers use the standard logical report locations.
            name = 'context' if 'categories' in report else ('index' if 'notices' in report else 'ast')
            source = root / '.agentsmd' / (name + '.json')
        path = Path(source).resolve()
        name = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        if name in named:
            raise ValueError(f'duplicate analysis report input: {name}')
        named[name] = report
    return named


def read_json(path):
    from snapshots import read_report
    return read_report(path)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def ledger_path(root, mapping, explicit=None):
    """Keep a selected preview paired with its own evidence by default."""
    if explicit is not None: return Path(explicit)
    if mapping is not None and 'preview' in mapping:
        from guidepaths import preview_directory, contained_path
        directory = preview_directory(root, mapping['preview']['directory'])
        return contained_path(root, (directory / 'evidence.draft.json').relative_to(Path(root).resolve()).as_posix())
    return Path(root) / '.agentsmd/evidence.json'


def pin_artifact(path, selected, dependencies, validate, label, *, allow_missing=False):
    """Match a selected copy by JSON value and pin the owner's exact bytes until commit."""
    from guidewrites import read_bytes
    from schemas import require
    if path not in dependencies:
        dependencies[path] = read_bytes(path)
    raw = dependencies[path]
    if raw is None and allow_missing:
        return
    if raw is not None:
        owner = json.loads(raw)
        require(validate(owner))
        if owner == selected:
            return
    raise ValueError(f'select the current {label} at {path}; reconcile changes before retrying')


def pin_map(root, mapping, dependencies, *, allow_missing=False, required_format=None):
    from guidepaths import contained_path
    from schemas import mapping_errors
    preview = 'preview' in mapping
    name = 'modules.draft.json' if preview else 'modules.json'
    relative = ledger_path(root, mapping).with_name(name).relative_to(root)
    path = contained_path(root, relative.as_posix())
    kind = required_format or ('preview' if preview else 'final')
    if required_format and mapping.get('guide_format') != required_format:
        raise ValueError(f'select the current {kind} map at {path}')
    pin_artifact(path, mapping, dependencies, mapping_errors, f'{kind} map',
                 allow_missing=allow_missing and not preview)


def check_ledger_owner(root, mapping, ledger, *, label='evidence'):
    """Check the original identities before capture or relocation can replace them."""
    root = Path(root).resolve()
    if 'root' in ledger and Path(ledger['root']).resolve() != root:
        raise ValueError(f'{label} ledger root mismatch')
    if mapping is None:
        return
    if Path(mapping['root']).resolve() != root:
        raise ValueError('module map root mismatch')
    documents = {m['id']: m['document'] for m in mapping['modules']}
    for claim in ledger['claims']:
        if documents.get(claim['module']) != claim['document']:
            raise ValueError(f"{claim['id']}: {label} module/document mismatch")


def capture_destination(root, mapping, path):
    """Reserve project and session ledgers for their own maps, even before creation."""
    from guidepaths import contained_path
    expected = ledger_path(root, mapping)
    path = path.parent.resolve() / path.name
    if path == expected:
        return contained_path(root, path.relative_to(root).as_posix())
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink > 1)):
        raise ValueError(f'evidence output must be an unshared regular file: {path}')
    # A custom copy is allowed. Never treat another project's or session's
    # managed path as a custom copy, including on case-insensitive volumes.
    name = path.name.casefold()
    if ((name == 'evidence.json' and path.parent.name.casefold() == '.agentsmd')
            or (name == 'evidence.draft.json' and any(
                p.name.casefold() == 'drafts' and p.parent.name.casefold() == '.agentsmd' for p in path.parents))):
        raise ValueError(f'evidence output belongs to a different project or session; expected {expected}')
    return path


def safe_path(root, relative):
    root = Path(root).resolve()
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError(f'expected project-relative path: {relative}')
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f'path outside project: {relative}')
    return path


class CheckedFiles:
    """Track disk reads across validation passes without retaining whole source files."""

    def __init__(self, root):
        self.root = root
        self.hashes = {}

    def batch(self, entries):
        # Planned outputs use their proposed bytes, never a fingerprint of the
        # file they will replace. Only fallbacks to disk become dependencies.
        return BatchPaths(self.root, entries, read_bytes=self.read_bytes)

    def read_bytes(self, path):
        raw = path.read_bytes()
        current = digest(raw)
        if self.hashes.setdefault(path, current) != current:
            raise ValueError(f'input changed during validation: {path}; retry')
        return raw

    def recheck(self):
        for path, expected in self.hashes.items():
            if not path.is_file() or digest(path.read_bytes()) != expected:
                raise ValueError(f'input changed since validation: {path}; retry')


def project_bytes(root, path, texts=None):
    """Read a resolved project path from the proposed batch before consulting disk.

    Promotion supplies the exact bytes to be written, including original line
    endings. In-memory callers may also supply UTF-8 document strings.
    """
    if texts is not None:
        relative = path.relative_to(root).as_posix()
        batch = batch_paths(root, texts)
        data = batch.get(relative)
        if data is not None:
            return data.encode('utf-8') if isinstance(data, str) else data
        return batch.read_bytes(path)
    return path.read_bytes()


def document_text(root, document, texts=None):
    """Only the Markdown parser sees newline-normalized text."""
    from markdownlinks import normalize_newlines
    raw = project_bytes(root, safe_path(root, document), texts)
    return normalize_newlines(raw.decode('utf-8'))


def load_reports(root, paths=None, pinned=None):
    root = Path(root).resolve()
    import snapshots
    pinned = dict(pinned or {})
    if not paths:
        directory = root / '.agentsmd'
        key = str(directory.resolve())
        if key not in pinned:
            pinned[key] = snapshots.manifest(directory)
        paths = snapshots.paths(directory, pinned=pinned[key])
    else:
        paths = list(paths)
    # Pin each manifest once even if publication happens between individual reads.
    reports = []
    for path in paths:
        path = Path(path)
        key = str(path.parent.resolve())
        if key not in pinned:
            pinned[key] = snapshots.manifest(path.parent)
        report = snapshots.read_report(path, pinned[key])
        from schemas import report_errors, require
        require(report_errors(report, str(path)))
        report = Report(report)
        report.source = path.resolve()
        reports.append(report)
    if any(value is None and snapshots.manifest(directory) is not None for directory, value in pinned.items()):
        raise ValueError('analysis generation appeared while reading legacy reports; retry')
    if not reports:
        raise ValueError('no analysis reports found')
    for report in reports:
        if Path(report['root']).resolve() != root:
            raise ValueError('report root does not match project root')
    generations = {r.get('snapshot_id') for r in reports}
    if len(generations) > 1:
        raise ValueError('reports belong to different analysis generations')
    scopes = [r.get('scope', {}).get('selection_hash') for r in reports]
    if len(set(scopes)) > 1:
        raise ValueError('reports use different selection scopes; rerun analyze.py')
    return reports


def require_current_selection(root, reports, operation):
    from scanpolicy import current_selection
    if not reports or current_selection(root, reports[0].get('scope'))['scope'] != reports[0].get('scope'):
        raise ValueError(f'analysis selection is stale; reanalyze and reconcile the module map before {operation}')


def require_current_analysis(root, reports, operation, *, texts=None):
    """Use the same live selection and file fingerprints for rebuild and publication."""
    require_current_selection(root, reports, operation)
    for path, file in file_map(reports).items():
        if file.get('content_hash') and digest(project_bytes(root, safe_path(root, path), texts)) != file['content_hash']:
            raise ValueError(f'{path}: source index stale; reanalyze before {operation}')


def file_map(reports):
    files = {}
    for report in reports:
        for file in report.get('files') or []:
            before = files.get(file['path'], {})
            if before.get('content_hash') and file.get('content_hash') and before['content_hash'] != file['content_hash']:
                raise ValueError(f"inconsistent snapshots: {file['path']}")
            files[file['path']] = {**before, **file}
    return files
