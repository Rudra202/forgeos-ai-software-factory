"""Database-backed ``RepositorySnapshotReader`` (forge-control port) for agents.

Read-only by construction: it only issues SELECTs against one *completed* snapshot. forge-api must have
authorized the caller for the snapshot's project before building one (agents never see user identity).
Not yet wired into workflow runs: that is Phase 5 (agents consuming snapshots).
"""

from __future__ import annotations

import uuid

from forge_control.contracts import FileEntry
from forge_control.repository import (
    DirectoryListing,
    RepositoryRef,
    SnapshotFile,
    SnapshotFileNotFound,
    SnapshotFileUnavailable,
    SnapshotInfo,
    normalize_repo_path,
)
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models import ProjectRepository, RepositorySnapshot, SnapshotDirectory
from app.models import SnapshotFile as SnapshotFileRow

MAX_LIST = 10_000


class SnapshotNotReady(LookupError):
    pass


class DbSnapshotReader:
    def __init__(self, maker: sessionmaker[Session], snapshot_id: uuid.UUID) -> None:
        self._maker, self._id = maker, snapshot_id
        with self._maker() as s:
            row = s.execute(select(RepositorySnapshot, ProjectRepository)
                            .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
                            .where(RepositorySnapshot.id == snapshot_id)).first()
            if row is None or row[0].status != "completed":
                raise SnapshotNotReady(str(snapshot_id))
            snap, repo = row
            self._info = SnapshotInfo(
                snapshot_id=str(snap.id),
                repository=RepositoryRef(provider="github", owner=repo.owner, name=repo.name,
                                         default_branch=repo.default_branch, private=repo.private),
                branch=snap.branch, commit_sha=snap.commit_sha, ingested_at=snap.finished_at,
                file_count=snap.file_count, total_bytes=snap.stored_bytes, skipped=dict(snap.skipped or {}),
                simulated=snap.simulated,
            )

    def info(self) -> SnapshotInfo:
        return self._info

    def _metadata(self, prefix: str = "", limit: int = MAX_LIST, after: str | None = None) -> list[SnapshotFile]:
        stmt = select(SnapshotFileRow.path, SnapshotFileRow.size, SnapshotFileRow.sha256, SnapshotFileRow.content_status) \
            .where(SnapshotFileRow.snapshot_id == self._id)
        if prefix:
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where((SnapshotFileRow.path == prefix) | SnapshotFileRow.path.like(f"{escaped}/%", escape="\\"))
        if after is not None:
            stmt = stmt.where(SnapshotFileRow.path > after)  # keyset page on the (snapshot_id, path) index
        with self._maker() as s:
            rows = s.execute(stmt.order_by(SnapshotFileRow.path).limit(max(0, limit))).all()
        return [SnapshotFile(path=p, size=sz, sha256=h, content_status=cs) for p, sz, h, cs in rows]

    def list_dir(self, path: str = "") -> DirectoryListing:
        """Immediate children only, via the (snapshot, parent) indexes: never loads the whole subtree."""
        base = normalize_repo_path(path, allow_root=True)
        with self._maker() as s:
            dirs = s.scalars(select(SnapshotDirectory.path).where(
                SnapshotDirectory.snapshot_id == self._id, SnapshotDirectory.parent == base)
                .order_by(SnapshotDirectory.path).limit(MAX_LIST)).all()
            rows = s.execute(select(SnapshotFileRow.path, SnapshotFileRow.size, SnapshotFileRow.sha256,
                                    SnapshotFileRow.content_status)
                             .where(SnapshotFileRow.snapshot_id == self._id, SnapshotFileRow.parent == base)
                             .order_by(SnapshotFileRow.path).limit(MAX_LIST)).all()
        return DirectoryListing(path=base, directories=tuple(d.rpartition("/")[2] for d in dirs),
                                files=tuple(SnapshotFile(path=p, size=sz, sha256=h, content_status=cs) for p, sz, h, cs in rows))

    def list_files(self, prefix: str = "", *, limit: int = 1000, after: str | None = None) -> list[SnapshotFile]:
        return self._metadata(normalize_repo_path(prefix, allow_root=True), min(limit, MAX_LIST), after)

    def read_file(self, path: str, max_bytes: int = 200_000) -> str:
        key = normalize_repo_path(path)
        with self._maker() as s:
            row = s.execute(select(SnapshotFileRow.content_status, SnapshotFileRow.content)
                            .where(SnapshotFileRow.snapshot_id == self._id, SnapshotFileRow.path == key)).first()
        if row is None:
            raise SnapshotFileNotFound(key)
        status, content = row
        if content is None:
            raise SnapshotFileUnavailable(f"{key}: {status}")
        return content.encode("utf-8")[: max(0, max_bytes)].decode("utf-8", errors="ignore")

    def list_tree(self) -> list[FileEntry]:
        return [FileEntry(path=f.path, kind="file", size=f.size) for f in self._metadata()]
