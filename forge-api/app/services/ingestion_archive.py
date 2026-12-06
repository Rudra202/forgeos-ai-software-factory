"""Safe, in-memory parsing of a repository tarball into indexed files. Nothing touches the filesystem.

The archive is never extracted to disk, and nothing in it is executed, imported, built or installed.
The gzip stream is read through a byte counter that aborts once decompressed output passes the total
limit (decompression bombs), and the tar is read in streaming mode member by member:

* Layout: GitHub tarballs have exactly one top-level directory; every member must sit under it.
* Paths: each member path (minus the top directory) must pass ``normalize_repo_path`` (no absolute paths,
  ``..``, backslashes, drive letters, control characters). One unsafe path rejects the whole archive.
* Links and special files: symlinks and hard links are never followed or recreated (counted as skipped);
  devices, FIFOs etc. are skipped.
* Filtering: VCS internals, dependency/build directories and secret-looking files (``.env``, keys, ...)
  are not indexed at all (not even their paths), per ``forge_control.repository.exclusion_reason``.
* Limits: number of indexed files, per-file size (larger files keep metadata + hash only), total
  decompressed bytes. Duplicate paths reject the archive.
* Content: valid UTF-8 without NUL bytes is stored as text; anything else is ``binary`` (metadata + hash).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import tarfile
import zlib
from collections import Counter
from dataclasses import dataclass, field

from forge_control.repository import InvalidRepoPath, exclusion_reason, normalize_repo_path

#: Postgres B-tree index entries must stay well under ~2.7 KB.
MAX_PATH_BYTES = 1000
_READ_CHUNK = 64 * 1024


class IngestionFailed(Exception):
    """The archive is unacceptable. ``str(exc)`` is a safe, user-facing reason."""


@dataclass(frozen=True)
class Limits:
    max_files: int
    max_file_bytes: int
    max_total_bytes: int


@dataclass(frozen=True)
class IngestedFile:
    path: str
    size: int
    sha256: str
    content_status: str
    content: str | None


@dataclass
class IngestResult:
    files: list[IngestedFile] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    stored_bytes: int = 0
    decompressed_bytes: int = 0


class _CountingReader(io.RawIOBase):
    """Wraps a decompressing stream; raises once more than ``limit`` bytes have been produced."""

    def __init__(self, inner, limit: int) -> None:
        self._inner, self._limit, self.count = inner, limit, 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self._inner.read(len(buffer))
        self.count += len(data)
        if self.count > self._limit:
            raise IngestionFailed("Repository archive expands beyond the total size limit")
        buffer[: len(data)] = data
        return len(data)


def _classify(data: bytes) -> tuple[str, str | None]:
    if b"\x00" in data:
        return "binary", None
    try:
        return "stored", data.decode("utf-8")
    except UnicodeDecodeError:
        return "binary", None


def parse_archive(data: bytes, limits: Limits) -> IngestResult:
    """Parse a gzip tarball (GitHub's format). Raises ``IngestionFailed`` for anything unsafe or malformed."""
    # Allow some headroom for tar headers and padding on top of the content limit.
    stream_limit = limits.max_total_bytes + limits.max_total_bytes // 10 + 1024 * 1024
    reader = _CountingReader(gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb"), stream_limit)
    result = IngestResult()
    seen: set[str] = set()
    top: str | None = None
    indexed = 0
    try:
        with tarfile.open(fileobj=io.BufferedReader(reader, _READ_CHUNK), mode="r|") as tar:
            for member in tar:
                head, _, rest = member.name.partition("/")
                if top is None:
                    top = head
                if head != top or not head or head in (".", ".."):
                    raise IngestionFailed("Repository archive has an unexpected layout")
                if not rest.strip("/"):
                    continue  # the top-level directory itself
                try:
                    path = normalize_repo_path(rest)
                except InvalidRepoPath:
                    raise IngestionFailed("Repository archive contains an unsafe path") from None
                if member.isdir():
                    continue
                if member.issym() or member.islnk():
                    result.skipped["symlink"] += 1
                    continue
                if not member.isfile():
                    result.skipped["special_file"] += 1
                    continue
                if reason := exclusion_reason(path):
                    result.skipped[reason] += 1
                    continue
                if len(path.encode("utf-8")) > MAX_PATH_BYTES:
                    result.skipped["path_too_long"] += 1
                    continue
                if path in seen:
                    raise IngestionFailed("Repository archive contains a duplicate path")
                seen.add(path)
                indexed += 1
                if indexed > limits.max_files:
                    raise IngestionFailed(f"Repository has more than {limits.max_files} files to index")
                if member.size < 0:
                    raise IngestionFailed("Repository archive is malformed")
                handle = tar.extractfile(member)
                if handle is None:
                    raise IngestionFailed("Repository archive is malformed")
                digest = hashlib.sha256()
                if member.size > limits.max_file_bytes:
                    for chunk in iter(lambda: handle.read(_READ_CHUNK), b""):
                        digest.update(chunk)
                    result.files.append(IngestedFile(path, member.size, digest.hexdigest(), "too_large", None))
                    continue
                content = handle.read(member.size + 1)
                if len(content) != member.size:
                    raise IngestionFailed("Repository archive is truncated or malformed")
                digest.update(content)
                status, text = _classify(content)
                if status == "stored":
                    result.stored_bytes += member.size
                    if result.stored_bytes > limits.max_total_bytes:
                        raise IngestionFailed("Repository content exceeds the total size limit")
                result.files.append(IngestedFile(path, member.size, digest.hexdigest(), status, text))
    except IngestionFailed:
        raise
    except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile, OSError, ValueError):
        raise IngestionFailed("Repository archive is malformed") from None
    if top is None:
        raise IngestionFailed("Repository archive is empty")
    result.decompressed_bytes = reader.count
    return result
