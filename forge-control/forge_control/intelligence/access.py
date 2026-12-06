"""Bounded, read-only snapshot access for agents (the ``repo_snapshot`` tool).

Agents never get a database handle, a filesystem path or another project's snapshot: forge-api builds one
``BoundedSnapshotAccess`` over the ``RepositorySnapshotReader`` of the exact snapshot it authorized, and the
workflow engine hands it to an agent only through the ``repo_snapshot`` tool, which requires the ``repo:read``
permission on that workflow step.

Guarantees:
* Paths are snapshot-relative and normalized (``normalize_repo_path``); anything else is refused.
* Listing is paged (``list_files(after=...)``) and capped at ``max_files_listed``; contents are read only on
  request, at most ``max_files_read`` files, ``max_file_bytes`` per file and ``max_total_bytes`` overall.
  Exhausted budgets are reported, never exceeded.
* Binary, oversized (``too_large``) and missing files are reported as unavailable, never decoded.
* All text is passed through secret redaction before an agent sees it.
* Every file read is counted (paths only, never contents) for audit, and its line count is remembered so
  evidence line ranges can be verified.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from forge_control.contracts import FileEntry
from forge_control.intelligence.redaction import redact
from forge_control.repository import (
    DirectoryListing,
    InvalidRepoPath,
    RepositorySnapshotReader,
    SnapshotFile,
    SnapshotFileNotFound,
    SnapshotFileUnavailable,
    SnapshotInfo,
    normalize_repo_path,
)
from forge_control.tools.base import Tool, ToolResult, ToolSpec

LIST_PAGE = 1000
MAX_RECORDED_PATHS = 2000


@dataclass(frozen=True)
class AccessLimits:
    max_files_listed: int = 50_000
    max_files_read: int = 400
    max_file_bytes: int = 256 * 1024
    max_total_bytes: int = 16 * 1024 * 1024


@dataclass(frozen=True)
class TextFile:
    path: str
    text: str
    lines: int
    truncated: bool
    redactions: int


@dataclass
class RepoIndex:
    files: dict[str, SnapshotFile]
    truncated: bool

    def paths(self) -> list[str]:
        return sorted(self.files)

    def directories(self) -> set[str]:
        dirs: set[str] = set()
        for p in self.files:
            parts = p.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                dirs.add("/".join(parts[:i]))
        return dirs


@dataclass
class AccessStats:
    files_listed: int = 0
    files_read: int = 0
    bytes_read: int = 0
    redactions: int = 0
    unavailable: Counter = field(default_factory=Counter)
    budget_exhausted: bool = False
    read_paths: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"files_listed": self.files_listed, "files_read": self.files_read, "bytes_read": self.bytes_read,
                "redactions": self.redactions, "unavailable": dict(self.unavailable),
                "budget_exhausted": self.budget_exhausted}


class BoundedSnapshotAccess:
    """Budgeted, redacting, read-only view of one snapshot. Also satisfies ``RepositorySnapshotReader``."""

    def __init__(self, reader: RepositorySnapshotReader, limits: AccessLimits | None = None) -> None:
        self._reader = reader
        self.limits = limits or AccessLimits()
        self.stats = AccessStats()
        self._index: RepoIndex | None = None
        self._texts: dict[str, TextFile | None] = {}
        self._line_counts: dict[str, int] = {}
        self._raw: dict[str, str] = {}
        #: Memo for analyzers (parsed manifests, symbol tables, import graph). Bounded by the read budget.
        self.cache: dict[str, Any] = {}

    # -- identity and listing ---------------------------------------------------------------------

    def info(self) -> SnapshotInfo:
        return self._reader.info()

    def index(self) -> RepoIndex:
        if self._index is None:
            files: dict[str, SnapshotFile] = {}
            after: str | None = None
            truncated = False
            while True:
                page = self._reader.list_files("", limit=LIST_PAGE, after=after)
                for f in page:
                    if len(files) >= self.limits.max_files_listed:
                        truncated = True
                        break
                    files[f.path] = f
                if truncated or len(page) < LIST_PAGE:
                    break
                after = page[-1].path
            self._index = RepoIndex(files=files, truncated=truncated)
            self.stats.files_listed = len(files)
        return self._index

    def exists(self, path: str) -> bool:
        try:
            return self.meta(path) is not None
        except InvalidRepoPath:
            return False

    def meta(self, path: str) -> SnapshotFile | None:
        """Metadata of one file. Uses the index when built; otherwise a single-file lookup (no full listing)."""
        key = normalize_repo_path(path)
        if self._index is not None:
            return self._index.files.get(key)
        return next((f for f in self._reader.list_files(key, limit=1) if f.path == key), None)

    def line_count(self, path: str) -> int | None:
        """Lines of a file this access has read (None if never read): used to verify evidence."""
        return self._line_counts.get(path)

    # -- content ----------------------------------------------------------------------------------

    def read_text(self, path: str) -> TextFile | None:
        """Redacted text of one indexed file, or None (binary, too large, missing, or budget exhausted)."""
        key = normalize_repo_path(path)
        if key in self._texts:
            return self._texts[key]
        meta = self.meta(key)
        if meta is None:
            self.stats.unavailable["missing"] += 1
            return None
        if meta.content_status != "stored":
            self.stats.unavailable[meta.content_status] += 1
            self._texts[key] = None
            return None
        if self.stats.files_read >= self.limits.max_files_read or self.stats.bytes_read >= self.limits.max_total_bytes:
            self.stats.budget_exhausted = True
            self.stats.unavailable["budget"] += 1
            return None  # not cached: a later analysis with fresh budget could read it
        budget = min(self.limits.max_file_bytes, self.limits.max_total_bytes - self.stats.bytes_read)
        try:
            raw = self._reader.read_file(key, max_bytes=budget)
        except (SnapshotFileNotFound, SnapshotFileUnavailable):
            self.stats.unavailable["unavailable"] += 1
            self._texts[key] = None
            return None
        truncated = meta.size > budget
        if truncated:  # keep whole lines only, so line numbers stay exact
            raw = raw[: raw.rfind("\n") + 1] if "\n" in raw else ""
        redacted = redact(raw)
        lines = redacted.text.count("\n") + (0 if redacted.text.endswith("\n") or not redacted.text else 1)
        text = TextFile(key, redacted.text, lines, truncated, redacted.count)
        self.stats.files_read += 1
        self.stats.bytes_read += len(raw.encode("utf-8"))
        self.stats.redactions += redacted.count
        if len(self.stats.read_paths) < MAX_RECORDED_PATHS:
            self.stats.read_paths.append(key)
        self._texts[key] = text
        self._line_counts[key] = lines
        return text

    def read_raw(self, path: str) -> str | None:
        """Exact, *unredacted* content of one whole stored file, for computing patches against it.

        Only the patch machinery uses this (diffs must apply to the real bytes). Raw text must never be sent
        to a model, written to findings, events or logs. Returns None for missing, binary, oversized (above
        ``max_file_bytes``; a patch on truncated content would be wrong) or budget-exhausted files.
        """
        key = normalize_repo_path(path)
        if key in self._raw:
            return self._raw[key]
        meta = self.meta(key)
        if meta is None or meta.content_status != "stored" or meta.size > self.limits.max_file_bytes:
            return None
        if self.stats.files_read >= self.limits.max_files_read or self.stats.bytes_read + meta.size > self.limits.max_total_bytes:
            self.stats.budget_exhausted = True
            return None
        try:
            raw = self._reader.read_file(key, max_bytes=meta.size)
        except (SnapshotFileNotFound, SnapshotFileUnavailable):
            return None
        self.stats.files_read += 1
        self.stats.bytes_read += len(raw.encode("utf-8"))
        self._raw[key] = raw
        return raw

    # -- RepositorySnapshotReader / RepoReader compatibility -------------------------------------------

    def list_dir(self, path: str = "") -> DirectoryListing:
        return self._reader.list_dir(normalize_repo_path(path, allow_root=True))

    def list_files(self, prefix: str = "", *, limit: int = 1000, after: str | None = None) -> list[SnapshotFile]:
        base = normalize_repo_path(prefix, allow_root=True)
        paths = [p for p in self.index().paths() if (not base or p == base or p.startswith(f"{base}/"))
                 and (after is None or p > after)]
        return [self.index().files[p] for p in paths[: max(0, min(limit, LIST_PAGE))]]

    def read_file(self, path: str, max_bytes: int = 200_000) -> str:
        text = self.read_text(path)
        if text is None:
            raise SnapshotFileUnavailable(normalize_repo_path(path))
        return text.text.encode("utf-8")[: max(0, max_bytes)].decode("utf-8", errors="ignore")

    def list_tree(self) -> list[FileEntry]:
        return [FileEntry(path=f.path, kind="file", size=f.size) for f in self.index().files.values()]


class RepoSnapshotTool(Tool):
    """The only way an agent reaches repository content. Requires the ``repo:read`` permission.

    ``invoke`` offers a small JSON API (``list_dir``, ``read_file``, ``find_paths``) for future model-driven
    use; built-in agents use ``access`` directly. Unbound (no snapshot) it refuses everything.
    """

    spec = ToolSpec(key="repo_snapshot", description="Read-only, budgeted access to one authorized repository snapshot",
                    permissions=frozenset({"repo:read"}))

    def __init__(self, access: BoundedSnapshotAccess | None = None) -> None:
        self._access = access

    @property
    def access(self) -> BoundedSnapshotAccess | None:
        return self._access

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        if self._access is None:
            return ToolResult(ok=False, error="No repository snapshot is available to this step")
        op = args.get("op")
        try:
            if op == "list_dir":
                listing = self._access.list_dir(str(args.get("path", "")))
                return ToolResult(ok=True, output={"path": listing.path, "directories": list(listing.directories),
                                                   "files": [f.path for f in listing.files][:500]})
            if op == "read_file":
                text = self._access.read_text(str(args.get("path", "")))
                if text is None:
                    return ToolResult(ok=False, error="File unavailable (binary, too large, missing or budget exhausted)")
                return ToolResult(ok=True, output={"path": text.path, "text": text.text, "lines": text.lines,
                                                   "truncated": text.truncated})
            if op == "find_paths":
                needle = str(args.get("contains", "")).lower()[:100]
                hits = [p for p in self._access.index().paths() if needle and needle in p.lower()][:200]
                return ToolResult(ok=True, output={"paths": hits})
        except InvalidRepoPath:
            return ToolResult(ok=False, error="Invalid path")
        return ToolResult(ok=False, error="Unknown operation")
