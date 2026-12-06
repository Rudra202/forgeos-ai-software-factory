"""Path policy for proposed changes.

A proposed change may only touch a path that is safe *and* belongs to the authorized snapshot:

* ``normalize_repo_path`` rejects absolute paths, ``..`` traversal, backslashes, drive letters, NTFS streams,
  control characters and over-long paths;
* locations ingestion never indexes (VCS internals, dependency/build directories, secret-looking files such as
  ``.env`` or ``*.pem``) are refused, so a patch can't create or alter them;
* path segments must be portable (no Windows device names, no trailing dot or space);
* ``modify``/``delete`` need a stored text file of the snapshot (binary and oversized files can't be patched);
* ``add`` needs a path that does not exist, whose parents are not files, inside a directory that already exists
  in the snapshot. Symbolic links are never stored in snapshots, so a directory reached through a link is
  unknown here and adding beneath it is refused: a future patch application can't be steered through a link.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from forge_control.repository import InvalidRepoPath, SnapshotFile, exclusion_reason, normalize_repo_path

ChangeType = Literal["add", "modify", "delete"]
CHANGE_TYPES: tuple[str, ...] = ("add", "modify", "delete")
MAX_PATH_BYTES = 1000
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))})


class PatchPathError(ValueError):
    """A proposed path is unsafe or not allowed. ``str(exc)`` is a safe, user-facing reason."""


def check_change_path(path: object, change_type: str, *, files: Mapping[str, SnapshotFile],
                      directories: set[str]) -> str:
    """Return the normalized path, or raise ``PatchPathError``."""
    if change_type not in CHANGE_TYPES:
        raise PatchPathError("Unknown change type")
    if not isinstance(path, str):
        raise PatchPathError("Path must be a string")
    try:
        key = normalize_repo_path(path)
    except InvalidRepoPath as exc:
        raise PatchPathError(f"Unsafe path ({exc})") from None
    if len(key.encode("utf-8")) > MAX_PATH_BYTES:
        raise PatchPathError("Path too long")
    if exclusion_reason(key) is not None:
        raise PatchPathError("Path is a VCS, dependency/build or secret location that changes may not touch")
    for segment in key.split("/"):
        if segment.endswith((".", " ")) or segment.split(".")[0].lower() in _RESERVED:
            raise PatchPathError("Path segment is not portable")
    meta = files.get(key)
    if change_type in ("modify", "delete"):
        if meta is None:
            raise PatchPathError("File is not in the analysed snapshot")
        if meta.content_status != "stored":
            raise PatchPathError(f"File can't be patched ({meta.content_status.replace('_', ' ')})")
        return key
    if meta is not None or key in directories:
        raise PatchPathError("Path already exists in the snapshot")
    parts = key.split("/")
    for i in range(1, len(parts)):
        if "/".join(parts[:i]) in files:
            raise PatchPathError("A parent of this path is a file")
    parent = "/".join(parts[:-1])
    if parent and parent not in directories:
        raise PatchPathError("New files may only be added to directories that exist in the snapshot")
    return key
