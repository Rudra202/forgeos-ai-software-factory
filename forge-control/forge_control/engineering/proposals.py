"""In-memory proposal workspace and the two tools that expose it to agents.

A patch is *data*: proposed file contents kept apart from the repository. Nothing here writes to a working
tree, a repository or GitHub. forge-api creates one ``ProposalWorkspace`` per job, persists it afterwards, and
never applies it.

* ``proposal_store`` (permission ``patch:propose``): the only way to add a proposed file. The store, not the agent,
  validates the path (``check_change_path``), reads the exact base content, converts new text to the file's line
  endings and computes the diff and hashes, so a stored diff always matches its content.
* ``proposal_reader`` (permission ``patch:read``): read-only view for review and validation steps.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from forge_control.engineering.diffs import detect_line_ending, diff_stats, make_diff, sha256_text, with_line_ending
from forge_control.engineering.paths import ChangeType, PatchPathError, check_change_path
from forge_control.intelligence.access import BoundedSnapshotAccess
from forge_control.tools.base import Tool, ToolResult, ToolSpec

MAX_PATCH_FILES = 20
MAX_NEW_FILE_BYTES = 512 * 1024
MAX_PATCH_BYTES = 2 * 1024 * 1024


@dataclass
class ProposedFile:
    path: str
    change_type: ChangeType
    base_sha256: str | None
    new_sha256: str | None
    line_ending: str
    diff: str
    additions: int
    deletions: int
    new_content: str | None
    reason: str = ""
    requirement_keys: tuple[str, ...] = ()
    unit_keys: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        return {"path": self.path, "change_type": self.change_type, "base_sha256": self.base_sha256,
                "new_sha256": self.new_sha256, "line_ending": self.line_ending, "additions": self.additions,
                "deletions": self.deletions, "reason": self.reason, "requirement_keys": list(self.requirement_keys),
                "unit_keys": list(self.unit_keys)}


@dataclass
class ProposalWorkspace:
    files: dict[str, ProposedFile] = field(default_factory=dict)
    rejected: list[dict[str, str]] = field(default_factory=list)
    generator: str = "placeholder"
    simulated: bool = True
    summary: str = ""
    notes: list[str] = field(default_factory=list)
    #: Original content per path (unredacted; never leaves forge-control/forge-api).
    originals: dict[str, str | None] = field(default_factory=dict)

    def total_bytes(self) -> int:
        return sum(len((f.new_content or "").encode("utf-8")) + len(f.diff.encode("utf-8")) for f in self.files.values())

    def digest(self) -> str:
        """Identity of the proposed change set (what an approval is bound to)."""
        h = hashlib.sha256()
        for path in sorted(self.files):
            f = self.files[path]
            h.update(f"{path}\0{f.change_type}\0{f.base_sha256 or '-'}\0{f.new_sha256 or '-'}\n".encode())
        return h.hexdigest()

    def reject(self, path: str, reason: str) -> None:
        if len(self.rejected) < 200:
            self.rejected.append({"path": str(path)[:300], "reason": reason[:300]})


def patch_digest(files: Sequence[Mapping[str, Any]]) -> str:
    """Same digest from persisted rows (path, change_type, base_sha256, new_sha256)."""
    h = hashlib.sha256()
    for f in sorted(files, key=lambda f: f["path"]):
        h.update(f"{f['path']}\0{f['change_type']}\0{f.get('base_sha256') or '-'}\0{f.get('new_sha256') or '-'}\n".encode())
    return h.hexdigest()


class ProposalStore(Tool):
    spec = ToolSpec(key="proposal_store", description="Record proposed file changes (never applied)",
                    permissions=frozenset({"patch:propose"}))

    def __init__(self, workspace: ProposalWorkspace | None = None, access: BoundedSnapshotAccess | None = None) -> None:
        self.workspace = workspace
        self.access = access

    def propose(self, path: str, change_type: ChangeType, new_text: str | None, *, reason: str = "",
                requirement_keys: Sequence[str] = (), unit_keys: Sequence[str] = ()) -> ProposedFile | None:
        """Validate and record one change; returns None (and records why) when it is refused."""
        ws, access = self.workspace, self.access
        if ws is None or access is None:
            raise RuntimeError("No proposal workspace is bound to this step")
        index = access.index()
        try:
            key = check_change_path(path, change_type, files=index.files, directories=index.directories())
        except PatchPathError as exc:
            ws.reject(str(path), str(exc))
            return None
        if key in ws.files:
            ws.reject(key, "File already changed in this proposal")
            return None
        if len(ws.files) >= MAX_PATCH_FILES:
            ws.reject(key, f"Too many files (max {MAX_PATCH_FILES})")
            return None
        old: str | None = None
        base_sha: str | None = None
        if change_type != "add":
            old = access.read_raw(key)
            meta = index.files[key]
            if old is None:
                ws.reject(key, "Base content unavailable (too large or read budget exhausted)")
                return None
            if sha256_text(old) != meta.sha256:
                ws.reject(key, "Stored base content does not match its recorded hash")
                return None
            base_sha = meta.sha256
        ending = detect_line_ending(old)
        new: str | None = None
        if change_type != "delete":
            if new_text is None:
                ws.reject(key, "No content")
                return None
            new = with_line_ending(new_text, ending) if ending in ("lf", "crlf") else new_text.replace("\r\n", "\n")
            if len(new.encode("utf-8")) > MAX_NEW_FILE_BYTES:
                ws.reject(key, "Proposed file too large")
                return None
            if "\x00" in new:
                ws.reject(key, "Proposed content is not text")
                return None
            if old is not None and new == old:
                ws.reject(key, "No change")
                return None
        diff = make_diff(key, old, new)
        adds, dels = diff_stats(diff)
        proposed = ProposedFile(path=key, change_type=change_type, base_sha256=base_sha,
                                new_sha256=sha256_text(new) if new is not None else None,
                                line_ending=ending if change_type != "add" else detect_line_ending(new), diff=diff,
                                additions=adds, deletions=dels, new_content=new, reason=reason[:500],
                                requirement_keys=tuple(requirement_keys)[:20], unit_keys=tuple(unit_keys)[:20])
        if ws.total_bytes() + len(diff.encode()) + len((new or "").encode()) > MAX_PATCH_BYTES:
            ws.reject(key, "Patch size limit reached")
            return None
        ws.files[key] = proposed
        ws.originals[key] = old
        return proposed

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        if self.workspace is None:
            return ToolResult(ok=False, error="No proposal workspace is bound to this step")
        return ToolResult(ok=True, output={"files": sorted(self.workspace.files)})


class ProposalReader(Tool):
    spec = ToolSpec(key="proposal_reader", description="Read the proposed change set (read-only)",
                    permissions=frozenset({"patch:read"}))

    def __init__(self, workspace: ProposalWorkspace | None = None) -> None:
        self._workspace = workspace

    @property
    def workspace(self) -> ProposalWorkspace | None:
        return self._workspace

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        if self._workspace is None:
            return ToolResult(ok=False, error="No proposal is bound to this step")
        return ToolResult(ok=True, output={"files": [f.summary() for f in self._workspace.files.values()]})
