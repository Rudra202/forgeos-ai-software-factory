"""Unified diffs: creation, parsing and verified application (pure text; nothing touches a filesystem).

Lines are split on ``\\n`` only, so ``\\r\\n`` endings stay part of each line and are preserved exactly. A final
line without a newline is marked with ``\\ No newline at end of file`` (as git does), so every diff applies back
to precisely the content it was made from: ``apply_unified_diff(old, make_diff(path, old, new)) == new``.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

NO_NEWLINE = "\\ No newline at end of file\n"
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
LineEnding = Literal["lf", "crlf", "mixed", "none"]


class PatchApplyError(ValueError):
    """The diff does not apply to the given base content."""


def split_lines(text: str | None) -> list[str]:
    if not text:
        return []
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def detect_line_ending(text: str | None) -> LineEnding:
    if not text or "\n" not in text:
        return "none"
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    if crlf and lf:
        return "mixed"
    return "crlf" if crlf else "lf"


def with_line_ending(text: str, ending: LineEnding) -> str:
    """Convert proposed text to the file's convention (LF for new, mixed or newline-free files)."""
    normalized = text.replace("\r\n", "\n")
    return normalized.replace("\n", "\r\n") if ending == "crlf" else normalized


def make_diff(path: str, old: str | None, new: str | None, *, context: int = 3) -> str:
    a, b = split_lines(old), split_lines(new)
    fromfile = f"a/{path}" if old is not None else "/dev/null"
    tofile = f"b/{path}" if new is not None else "/dev/null"
    out: list[str] = []
    for line in difflib.unified_diff(a, b, fromfile, tofile, n=context):
        out.append(line if line.endswith("\n") else line + "\n" + NO_NEWLINE)
    return "".join(out)


@dataclass(frozen=True)
class DiffLine:
    tag: Literal[" ", "-", "+"]
    old_no: int | None
    new_no: int | None
    text: str  # without its line ending


def iter_diff_lines(diff: str) -> Iterator[DiffLine]:
    """Hunk lines with their old/new line numbers (for review evidence and display)."""
    old_no = new_no = 0
    in_hunk = False
    for line in split_lines(diff):
        m = _HUNK.match(line)
        if m:
            old_no, new_no, in_hunk = int(m.group(1)), int(m.group(3)), True
            continue
        if not in_hunk or not line or line[0] not in " -+":
            continue
        text = line[1:].rstrip("\n").rstrip("\r")
        if line[0] == " ":
            yield DiffLine(" ", old_no, new_no, text)
            old_no, new_no = old_no + 1, new_no + 1
        elif line[0] == "-":
            yield DiffLine("-", old_no, None, text)
            old_no += 1
        else:
            yield DiffLine("+", None, new_no, text)
            new_no += 1


def diff_stats(diff: str) -> tuple[int, int]:
    adds = dels = 0
    for d in iter_diff_lines(diff):
        adds += d.tag == "+"
        dels += d.tag == "-"
    return adds, dels


def apply_unified_diff(old: str | None, diff: str) -> str:
    """Apply a single-file unified diff to ``old``; raise ``PatchApplyError`` on any mismatch."""
    src = split_lines(old)
    lines = split_lines(diff)
    out: list[str] = []
    pos = 0
    i = 0
    while i < len(lines) and not lines[i].startswith("@@"):
        i += 1
    while i < len(lines):
        m = _HUNK.match(lines[i])
        if not m:
            raise PatchApplyError("Malformed hunk header")
        old_start, old_len = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
        start = old_start - 1 if old_len else old_start
        if start < pos or start > len(src):
            raise PatchApplyError("Hunk out of order or beyond the end of the file")
        out.extend(src[pos:start])
        pos = start
        i += 1
        while i < len(lines) and not lines[i].startswith("@@"):
            line = lines[i]
            tag, body = line[:1], line[1:]
            if i + 1 < len(lines) and lines[i + 1] == NO_NEWLINE:
                body = body[:-1] if body.endswith("\n") else body
                i += 1
            if tag == " " or tag == "-":
                if pos >= len(src) or src[pos] != body:
                    raise PatchApplyError("Context does not match the base content (stale or altered patch)")
                if tag == " ":
                    out.append(body)
                pos += 1
            elif tag == "+":
                out.append(body)
            elif line != NO_NEWLINE:
                raise PatchApplyError("Malformed diff line")
            i += 1
    out.extend(src[pos:])
    return "".join(out)
