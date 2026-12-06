"""Applying an approved patch to a ForgeOS-managed working copy, and rolling it back (pure, verified, no I/O).

A working copy is a copy-on-write *overlay* on top of an immutable snapshot: only changed files are recorded
(``path -> OverlayEntry``); every other file is the snapshot's. Nothing is written to a host filesystem, a
repository or GitHub. Materializing a working copy into files happens only inside a validated sandbox provider.

``apply_patch`` refuses (``ApplicationRefused``, with a safe reason and per-file problems) unless:

1. the patch rows reproduce the approved fingerprint (digest) exactly: no file added, dropped or altered;
2. the patch was made from the working copy's snapshot and commit;
3. every path passes ``check_change_path`` against that snapshot (traversal, absolute, symlinked, VCS, secret and
   binary paths are refused; changes outside the approved file list can't exist because the digest covers it);
4. each file's *current* working-copy content equals the patch's base (hash-checked): nothing changed since;
5. each diff applies to that content and reproduces the approved new content and hash, and re-diffing gives the
   stored diff (the resulting diff is verified, not trusted).

``rollback`` restores the snapshot state of an application's files only when every file still has exactly the
content the application produced; any later modification makes it refuse.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from forge_control.engineering.diffs import PatchApplyError, apply_unified_diff, make_diff, sha256_text
from forge_control.engineering.paths import PatchPathError, check_change_path
from forge_control.engineering.proposals import patch_digest
from forge_control.repository import SnapshotFile


class ApplicationRefused(Exception):
    def __init__(self, reason: str, problems: Sequence[Mapping[str, str]] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.problems = [dict(p) for p in problems][:100]


@dataclass(frozen=True)
class OverlayEntry:
    """A working-copy file that differs from the snapshot: new content, or ``content=None`` for a deletion."""

    content: str | None

    @property
    def sha256(self) -> str | None:
        return sha256_text(self.content) if self.content is not None else None


@dataclass(frozen=True)
class AppliedFile:
    path: str
    change_type: str
    before_sha256: str | None
    before_source: str  # snapshot | overlay | absent
    after_sha256: str | None


@dataclass
class ApplicationResult:
    files: list[AppliedFile]
    #: Overlay changes to write: path -> entry (content None = deleted).
    overlay: dict[str, OverlayEntry] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)


def _current(path: str, overlay: Mapping[str, OverlayEntry], files: Mapping[str, SnapshotFile],
             read_snapshot: Callable[[str], str | None]) -> tuple[str | None, str]:
    """(content or None if absent, source) of a path in the working copy."""
    if path in overlay:
        return overlay[path].content, "overlay"
    if path in files:
        return read_snapshot(path), "snapshot"
    return None, "absent"


def apply_patch(*, patch_files: Sequence[Mapping[str, Any]], approved_digest: str, patch_digest_stored: str,
                patch_commit: str, copy_commit: str, files: Mapping[str, SnapshotFile], directories: set[str],
                overlay: Mapping[str, OverlayEntry], read_snapshot: Callable[[str], str | None]) -> ApplicationResult:
    checks: list[dict[str, Any]] = []
    digest = patch_digest(patch_files)
    if digest != approved_digest or digest != patch_digest_stored:
        raise ApplicationRefused("The patch does not match the approved fingerprint")
    checks.append({"check": "fingerprint", "status": "passed", "detail": digest})
    if patch_commit != copy_commit:
        raise ApplicationRefused(f"The patch was made from commit {patch_commit[:12]}, not the working copy's {copy_commit[:12]}")
    checks.append({"check": "base_commit", "status": "passed", "detail": copy_commit})
    if not patch_files:
        raise ApplicationRefused("The patch contains no files")
    problems: list[dict[str, str]] = []
    for f in patch_files:
        try:
            check_change_path(f["path"], f["change_type"], files=files, directories=directories)
        except PatchPathError as exc:
            problems.append({"path": str(f["path"])[:300], "problem": str(exc)})
    if problems:
        raise ApplicationRefused("Unsafe or invalid paths", problems)
    checks.append({"check": "path_policy", "status": "passed", "detail": f"{len(patch_files)} path(s)"})

    result = ApplicationResult(files=[], checks=checks)
    for f in sorted(patch_files, key=lambda f: f["path"]):
        path, change = f["path"], f["change_type"]
        current, source = _current(path, overlay, files, read_snapshot)
        if change == "add":
            if current is not None:
                problems.append({"path": path, "problem": "already exists in the working copy"})
                continue
        else:
            if current is None:
                problems.append({"path": path, "problem": "missing from the working copy"})
                continue
            if source == "snapshot" and sha256_text(current) != files[path].sha256:
                problems.append({"path": path, "problem": "snapshot content does not match its recorded hash"})
                continue
            if sha256_text(current) != f.get("base_sha256"):
                problems.append({"path": path, "problem": "working copy differs from the patch base (changed since)"})
                continue
        try:
            rebuilt = apply_unified_diff(current, f["diff"])
        except PatchApplyError as exc:
            problems.append({"path": path, "problem": f"diff does not apply: {exc}"})
            continue
        new = f.get("new_content")
        if change == "delete":
            if rebuilt != "" or new is not None:
                problems.append({"path": path, "problem": "deletion diff does not remove the whole file"})
                continue
        elif rebuilt != new or sha256_text(rebuilt) != f.get("new_sha256"):
            problems.append({"path": path, "problem": "applying the diff does not reproduce the approved content"})
            continue
        if make_diff(path, current, None if change == "delete" else rebuilt) != f["diff"]:
            problems.append({"path": path, "problem": "the resulting diff differs from the approved diff"})
            continue
        result.files.append(AppliedFile(path=path, change_type=change,
                                        before_sha256=sha256_text(current) if current is not None else None,
                                        before_source=source,
                                        after_sha256=sha256_text(rebuilt) if change != "delete" else None))
        result.overlay[path] = OverlayEntry(None if change == "delete" else rebuilt)
    if problems:
        raise ApplicationRefused("The patch can't be applied to the working copy", problems)
    result.checks.append({"check": "base_content", "status": "passed", "detail": f"{len(result.files)} file(s) match the patch base"})
    result.checks.append({"check": "resulting_diff", "status": "passed", "detail": "every resulting diff equals the approved diff"})
    return result


def rollback(*, applied: Sequence[AppliedFile], overlay: Mapping[str, OverlayEntry]) -> list[str]:
    """Paths whose overlay entries to remove (restoring the snapshot), or ``ApplicationRefused``."""
    problems = []
    for f in applied:
        if f.before_source != "snapshot" and f.before_source != "absent":
            problems.append({"path": f.path, "problem": "the state before this application was not the snapshot"})
            continue
        entry = overlay.get(f.path)
        if entry is None:
            problems.append({"path": f.path, "problem": "the applied change is no longer in the working copy"})
            continue
        if entry.sha256 != f.after_sha256:
            problems.append({"path": f.path, "problem": "modified after the application"})
    if problems:
        raise ApplicationRefused("Rollback refused: the working copy changed after this application", problems)
    return [f.path for f in applied]
