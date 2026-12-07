"""Validation of generated application files.

Generated files are untrusted model output. Before anything is stored or exported every file passes
``validate_files``: relative POSIX paths only (no absolute paths, drive letters, backslashes, ``..``, empty or
``.`` segments, control characters), an allow-list of characters and extensions, no secrets files (``.env*``),
no VCS or dependency directories, no case-insensitive duplicates (Windows/macOS checkouts), and bounded file count,
per-file size and total size. Content is plain UTF-8 text without NUL bytes. Symlinks cannot be represented: a
file is only ever a (path, text) pair, and ZIP export writes regular-file entries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_FILES = 80
MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 1_500_000
MAX_PATH_CHARS = 200
MAX_DEPTH = 12

# Next.js route folders use [param], [...slug] and (group); "@" appears in parallel routes.
_SEGMENT = re.compile(r"^[A-Za-z0-9_@()\[\]][A-Za-z0-9._@()\[\]-]*$")
ALLOWED_EXTENSIONS = frozenset({
    "ts", "tsx", "js", "jsx", "mjs", "cjs", "json", "css", "scss", "md", "mdx", "html", "svg", "txt", "yml", "yaml",
    "gitignore", "eslintrc", "prettierrc", "editorconfig", "nvmrc", "npmrc",
})
_FORBIDDEN_SEGMENTS = frozenset({".git", "node_modules", ".next", ".vercel", ".ssh"})
_DOTFILE_NAMES = frozenset({".gitignore", ".eslintrc", ".eslintrc.json", ".prettierrc", ".prettierrc.json",
                            ".editorconfig", ".nvmrc"})


class AppFileError(ValueError):
    """A generated file or file set is invalid. ``str(exc)`` is safe to show to users."""


@dataclass(frozen=True)
class AppFile:
    path: str
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "content": self.content}


def validate_path(path: object) -> str:
    """Return the path if it is a safe relative POSIX file path, else raise ``AppFileError``."""
    if not isinstance(path, str) or not path:
        raise AppFileError("File path must be a non-empty string")
    shown = path[:80]
    if len(path) > MAX_PATH_CHARS:
        raise AppFileError(f"File path is too long: {shown!r}")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise AppFileError("File path contains control characters")
    if "\\" in path or path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", path):
        raise AppFileError(f"File path must be relative and use '/': {shown!r}")
    segments = path.split("/")
    if len(segments) > MAX_DEPTH:
        raise AppFileError(f"File path is nested too deeply: {shown!r}")
    for seg in segments:
        if seg in ("", ".", ".."):
            raise AppFileError(f"File path has an empty, '.' or '..' segment: {shown!r}")
        if seg.lower() in _FORBIDDEN_SEGMENTS:
            raise AppFileError(f"File path uses a forbidden directory or name: {shown!r}")
    name = segments[-1]
    lowered = name.lower()
    if lowered.startswith(".env"):
        raise AppFileError(f"Environment/secret files are not allowed: {shown!r}")
    for seg in segments[:-1]:
        if not _SEGMENT.match(seg):
            raise AppFileError(f"File path has unsupported characters: {shown!r}")
    if name.startswith("."):
        if lowered not in _DOTFILE_NAMES:
            raise AppFileError(f"Unsupported dotfile: {shown!r}")
        return path
    if not _SEGMENT.match(name) or "." not in name:
        raise AppFileError(f"File name needs a supported extension: {shown!r}")
    if lowered.rsplit(".", 1)[1] not in ALLOWED_EXTENSIONS:
        raise AppFileError(f"Unsupported file type: {shown!r}")
    return path


def validate_content(path: str, content: object) -> str:
    if not isinstance(content, str):
        raise AppFileError(f"Content of {path!r} must be text")
    if "\x00" in content:
        raise AppFileError(f"Content of {path!r} contains NUL bytes")
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise AppFileError(f"{path!r} is larger than {MAX_FILE_BYTES} bytes")
    return content


def validate_files(files: list[AppFile]) -> list[AppFile]:
    """Validate a complete file set (one app version). Returns the files sorted by path."""
    if not files:
        raise AppFileError("The application has no files")
    if len(files) > MAX_FILES:
        raise AppFileError(f"Too many files ({len(files)}; limit {MAX_FILES})")
    seen: set[str] = set()
    total = 0
    for f in files:
        validate_path(f.path)
        validate_content(f.path, f.content)
        key = f.path.lower()
        if key in seen:
            raise AppFileError(f"Duplicate file path (case-insensitive): {f.path[:80]!r}")
        seen.add(key)
        total += len(f.content.encode("utf-8"))
    if total > MAX_TOTAL_BYTES:
        raise AppFileError(f"The application is larger than {MAX_TOTAL_BYTES} bytes in total")
    # A file and a directory with the same name cannot both exist on disk.
    for p in seen:
        parts = p.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in seen:
                raise AppFileError(f"A file is also used as a directory: {'/'.join(parts[:i])[:80]!r}")
    return sorted(files, key=lambda f: f.path)


def files_from_json(value: object) -> list[AppFile]:
    """Load a stored file list (``[{"path", "content"}]``) and validate it again."""
    if not isinstance(value, list):
        raise AppFileError("Stored files are malformed")
    out = []
    for item in value:
        if not isinstance(item, dict):
            raise AppFileError("Stored files are malformed")
        out.append(AppFile(item.get("path"), item.get("content")))  # type: ignore[arg-type]
    return validate_files(out)
