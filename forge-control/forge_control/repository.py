"""Read-only repository snapshot contracts for agents, plus the shared path policy.

forge-api ingests a repository at one exact commit into a stored *snapshot* and exposes it to
forge-control through ``RepositorySnapshotReader``. Agents can list directories, list files and read
text content; nothing in this interface can modify a snapshot, a repository or anything on disk, and
nothing here executes repository content.

The path policy (``normalize_repo_path``, ``exclusion_reason``) lives here so ingestion (forge-api) and
readers agree on what a valid path is and on which files are never indexed.
"""

from __future__ import annotations

import fnmatch
import posixpath
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Literal, Protocol, runtime_checkable

from forge_control.contracts import FileEntry

MAX_PATH_CHARS = 1024
ContentStatus = Literal["stored", "binary", "too_large"]


class InvalidRepoPath(ValueError):
    """A path that could escape the snapshot or is otherwise unsafe."""


class SnapshotFileNotFound(LookupError):
    pass


class SnapshotFileUnavailable(LookupError):
    """The file is indexed, but its content was not stored (binary or over the size limit)."""


def normalize_repo_path(path: str, *, allow_root: bool = False) -> str:
    """Return a canonical relative POSIX path, or raise ``InvalidRepoPath``.

    Rejects absolute paths, ``..`` segments, backslashes, drive letters and NTFS streams (``:``), NUL and
    other control characters, and over-long paths. ``.`` segments and duplicate slashes are collapsed.
    """
    if not isinstance(path, str):
        raise InvalidRepoPath("path must be a string")
    if len(path) > MAX_PATH_CHARS:
        raise InvalidRepoPath("path too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        raise InvalidRepoPath("path contains control characters")
    if "\\" in path or ":" in path:
        raise InvalidRepoPath("path contains a backslash or colon")
    if path.startswith("/"):
        raise InvalidRepoPath("absolute path")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise InvalidRepoPath("path escapes the repository")
    normalized = unicodedata.normalize("NFC", "/".join(parts))
    if not normalized and not allow_root:
        raise InvalidRepoPath("empty path")
    return normalized


#: Directories never indexed: VCS internals and generated dependency/build output.
EXCLUDED_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "bower_components", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", ".next", ".nuxt", "dist", "build", "out", "target", ".gradle",
    ".terraform", "coverage", ".cache", "vendor",
})
#: File-name patterns never indexed because they commonly hold secrets or local environment state.
SECRET_FILE_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "id_rsa", "id_rsa.*", "id_dsa",
    "id_ecdsa", "id_ed25519", "*.ppk", ".npmrc", ".pypirc", ".netrc", "_netrc", ".git-credentials",
    "credentials", "credentials.json", "*.tfstate", "*.tfstate.*", ".htpasswd", "secrets.y*ml",
)
#: Explicitly safe templates that match a secret pattern but contain placeholders by convention.
SECRET_FILE_ALLOW = (".env.example", ".env.sample", ".env.template")


def exclusion_reason(path: str) -> Literal["excluded_dir", "secret"] | None:
    """Why a normalized path is not indexed, or None if it is indexed."""
    parts = path.split("/")
    if any(p in EXCLUDED_DIRS for p in parts[:-1]):
        return "excluded_dir"
    name = parts[-1].lower()
    if name not in SECRET_FILE_ALLOW and any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_FILE_PATTERNS):
        return "secret"
    return None


# --- snapshot data ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class RepositoryRef:
    provider: str
    owner: str
    name: str
    default_branch: str
    private: bool

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class SnapshotInfo:
    """Identity and provenance of one ingested snapshot."""

    snapshot_id: str
    repository: RepositoryRef
    branch: str
    commit_sha: str
    ingested_at: datetime | None
    file_count: int
    total_bytes: int
    #: Files not indexed, by reason (excluded_dir, secret, symlink, ...).
    skipped: Mapping[str, int] = field(default_factory=dict)
    #: True when the repository came from the mock GitHub provider.
    simulated: bool = False


@dataclass(frozen=True)
class SnapshotFile:
    path: str
    size: int
    sha256: str
    content_status: ContentStatus


@dataclass(frozen=True)
class DirectoryListing:
    path: str
    directories: tuple[str, ...]
    files: tuple[SnapshotFile, ...]


@runtime_checkable
class RepositorySnapshotReader(Protocol):
    """Read-only access to one stored snapshot. Also satisfies the older ``RepoReader`` port."""

    def info(self) -> SnapshotInfo: ...

    def list_dir(self, path: str = "") -> DirectoryListing: ...

    def list_files(self, prefix: str = "", *, limit: int = 1000, after: str | None = None) -> list[SnapshotFile]:
        """Files ordered by path; ``after`` (a path from the previous page) continues a listing."""
        ...

    def read_file(self, path: str, max_bytes: int = 200_000) -> str: ...

    def list_tree(self) -> list[FileEntry]: ...


def directory_listing(path: str, files: Iterable[SnapshotFile]) -> DirectoryListing:
    """Immediate children of ``path`` (``""`` = root), given the snapshot's files (any order)."""
    base = normalize_repo_path(path, allow_root=True)
    prefix = f"{base}/" if base else ""
    dirs: set[str] = set()
    direct: list[SnapshotFile] = []
    for f in files:
        if not f.path.startswith(prefix):
            continue
        rest = f.path[len(prefix):]
        head, sep, _ = rest.partition("/")
        if sep:
            dirs.add(head)
        else:
            direct.append(f)
    return DirectoryListing(path=base, directories=tuple(sorted(dirs)),
                            files=tuple(sorted(direct, key=lambda f: f.path)))


class InMemorySnapshotReader:
    """A ``RepositorySnapshotReader`` over in-memory content (tests, fixtures, small snapshots).

    The mapping is copied into a read-only view, so callers cannot change the snapshot through it.
    ``None`` content marks a file whose content was not stored.
    """

    def __init__(self, info: SnapshotInfo, files: Mapping[str, SnapshotFile], contents: Mapping[str, str | None]):
        self._info = info
        self._files = MappingProxyType({normalize_repo_path(k): v for k, v in files.items()})
        self._contents = MappingProxyType({normalize_repo_path(k): v for k, v in contents.items()})

    def info(self) -> SnapshotInfo:
        return self._info

    def list_dir(self, path: str = "") -> DirectoryListing:
        return directory_listing(path, self._files.values())

    def list_files(self, prefix: str = "", *, limit: int = 1000, after: str | None = None) -> list[SnapshotFile]:
        base = normalize_repo_path(prefix, allow_root=True)
        matches = sorted((f for p, f in self._files.items() if (not base or p == base or p.startswith(f"{base}/"))
                          and (after is None or p > after)), key=lambda f: f.path)
        return matches[: max(0, limit)]

    def read_file(self, path: str, max_bytes: int = 200_000) -> str:
        key = normalize_repo_path(path)
        if key not in self._files:
            raise SnapshotFileNotFound(key)
        content = self._contents.get(key)
        if content is None:
            raise SnapshotFileUnavailable(f"{key}: {self._files[key].content_status}")
        data = content.encode("utf-8")[: max(0, max_bytes)]
        return data.decode("utf-8", errors="ignore")

    def list_tree(self) -> list[FileEntry]:
        return [FileEntry(path=f.path, kind="file", size=f.size) for f in sorted(self._files.values(), key=lambda f: f.path)]


def parent_paths(path: str) -> list[str]:
    """Breadcrumb paths for ``a/b/c`` -> ["a", "a/b", "a/b/c"]."""
    norm = normalize_repo_path(path, allow_root=True)
    if not norm:
        return []
    parts = norm.split("/")
    return [posixpath.join(*parts[: i + 1]) for i in range(len(parts))]
