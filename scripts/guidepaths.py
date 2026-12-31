"""Restrict generated guides and preview artifacts to the documented write scope."""
from functools import cached_property
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote, urlsplit

GUIDE_NAME = re.compile(r'AGENTS(?:\.[^. /][^/]*)?\.md', re.I)


class BatchPaths:
    """Look up a fixed set of project paths using the host filesystem's identity."""

    def __init__(self, root, entries, *, read_bytes=None):
        self.root = Path(root)
        self.entries = entries
        self.read_bytes = read_bytes or Path.read_bytes

    def _identity(self, relative):
        try:
            info = (self.root / relative).stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return info.st_dev, info.st_ino

    @cached_property
    def _by_identity(self):
        # Index once per batch. Never fold distinct files on a case-sensitive
        # volume or invent aliases for outputs that do not yet exist.
        return {identity: name for name in self.entries if (identity := self._identity(name)) is not None}

    def get(self, relative):
        if relative in self.entries:
            return self.entries[relative]
        if self.entries and (identity := self._identity(relative)) is not None:
            name = self._by_identity.get(identity)
            if name is not None:
                return self.entries[name]
        return None


def batch_paths(root, entries):
    return entries if isinstance(entries, BatchPaths) else BatchPaths(root, entries)


class GuideLinks:
    """Resolve local links to the same project target for hashing and relocation."""

    def __init__(self, root, documents=None):
        self.root = Path(root).resolve()
        self.documents = batch_paths(self.root, documents or {})

    def resolve(self, document, target):
        url = urlsplit(target)
        if url.scheme or url.netloc or not url.path:
            return None
        try:
            path = (self.root / Path(document).parent / unquote(url.path)).resolve()
            relative = path.relative_to(self.root).as_posix()
            mapped = self.documents.get(relative)
            if mapped is not None:
                path = (self.root / mapped).resolve()
                relative = path.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise ValueError(f'link outside project: {target}') from exc
        except RuntimeError as exc:
            raise ValueError(f'cannot resolve guide link: {target}') from exc
        return relative, url.query, url.fragment


def contained_path(root, relative):
    root = Path(root).resolve()
    if not isinstance(relative, str) or not relative or '\\' in relative:
        raise ValueError(f'expected normalized project-relative path: {relative}')
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts or p.as_posix() != relative or relative == '.':
        raise ValueError(f'expected normalized project-relative path: {relative}')
    current = root
    for part in p.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f'symlink guide/artifact target not allowed: {relative}')
    if not current.resolve().is_relative_to(root):
        raise ValueError(f'target outside project: {relative}')
    if current.exists() and (not current.is_file() or current.stat().st_nlink > 1):
        raise ValueError(f'target must be an unshared regular file: {relative}')
    return current


def guide_path(root, document):
    target = contained_path(root, document)
    if not GUIDE_NAME.fullmatch(target.name):
        raise ValueError(f'guide target must be AGENTS.md or AGENTS.<module>.md: {document}')
    parts = Path(document).parts[:-1]
    if any(part.startswith('.') for part in parts) and not (
        len(parts) >= 2 and parts[:2] == ('.agentsmd', 'drafts') and not any(p.startswith('.') for p in parts[2:])):
        raise ValueError(f'guide target in protected/analysis directory: {document}')
    if any(part in {'node_modules', 'vendor', 'dist', 'build', 'target'} for part in parts):
        raise ValueError(f'guide target in dependency/build directory: {document}')
    return target


def validate_targets(root, documents):
    paths, seen = [], set()
    for document in documents:
        path = guide_path(root, document)
        key = unicodedata.normalize('NFC', str(path)).casefold()
        if key in seen:
            raise ValueError(f'duplicate guide target (including case/path aliases): {document}')
        seen.add(key)
        paths.append(path)
    return paths


def preview_directory(root, directory):
    p = Path(directory)
    if p.parts[:2] != ('.agentsmd', 'drafts') or '..' in p.parts:
        raise ValueError('preview output must be .agentsmd/drafts or a subdirectory')
    # Validate components without requiring the directory itself to be a file.
    contained_path(root, (p / 'modules.draft.json').as_posix())
    return Path(root).resolve() / p
