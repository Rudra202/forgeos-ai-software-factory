"""Membership-scoped access to GitHub connections and repository snapshots.

Like ``repositories/tenancy.py``: every lookup that returns workspace data takes the acting user's id and
joins through ``workspace_members``, so a resource in another workspace is indistinguishable from one that
does not exist.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    GitHubConnection,
    Project,
    ProjectRepository,
    RepositorySnapshot,
    SnapshotDirectory,
    SnapshotFile,
    WorkspaceMember,
)


@dataclass(frozen=True)
class ConnectionAccess:
    connection: GitHubConnection
    role: str


@dataclass(frozen=True)
class SnapshotAccess:
    snapshot: RepositorySnapshot
    repository: ProjectRepository
    project: Project
    role: str


async def list_connections(db: AsyncSession, workspace_id: uuid.UUID) -> list[GitHubConnection]:
    """Caller must already have verified workspace membership."""
    rows = await db.execute(select(GitHubConnection).where(GitHubConnection.workspace_id == workspace_id)
                            .order_by(GitHubConnection.created_at))
    return list(rows.scalars())


async def get_connection_for_user(db: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID,
                                  connection_id: uuid.UUID) -> ConnectionAccess | None:
    row = (await db.execute(
        select(GitHubConnection, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == GitHubConnection.workspace_id)
        .where(GitHubConnection.id == connection_id, GitHubConnection.workspace_id == workspace_id,
               WorkspaceMember.user_id == user_id)
    )).first()
    return ConnectionAccess(row[0], row[1]) if row else None


async def get_project_repository(db: AsyncSession, project_id: uuid.UUID, *,
                                 lock: bool = False) -> ProjectRepository | None:
    """The project's *active* link (unlinked rows are history). Caller must already have verified access."""
    stmt = select(ProjectRepository).where(ProjectRepository.project_id == project_id,
                                           ProjectRepository.unlinked_at.is_(None))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_snapshots(db: AsyncSession, project_id: uuid.UUID,
                         limit: int = 50) -> list[tuple[RepositorySnapshot, ProjectRepository]]:
    """Snapshots of every repository ever linked to the project (history included), newest first."""
    rows = await db.execute(
        select(RepositorySnapshot, ProjectRepository)
        .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
        .where(ProjectRepository.project_id == project_id)
        .order_by(RepositorySnapshot.created_at.desc(), RepositorySnapshot.id.desc()).limit(limit))
    return [(s, r) for s, r in rows.all()]


async def active_ingestion(db: AsyncSession, project_repository_id: uuid.UUID) -> bool:
    return (await db.execute(select(RepositorySnapshot.id).where(
        RepositorySnapshot.project_repository_id == project_repository_id,
        RepositorySnapshot.status.in_(("queued", "ingesting"))).limit(1))).first() is not None


async def get_snapshot_for_user(db: AsyncSession, user_id: uuid.UUID, snapshot_id: uuid.UUID,
                                *, lock: bool = False) -> SnapshotAccess | None:
    stmt = (
        select(RepositorySnapshot, ProjectRepository, Project, WorkspaceMember.role)
        .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
        .join(Project, Project.id == ProjectRepository.project_id)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
        .where(RepositorySnapshot.id == snapshot_id, WorkspaceMember.user_id == user_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=RepositorySnapshot).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).first()
    return SnapshotAccess(*row) if row else None


async def list_files(db: AsyncSession, snapshot_id: uuid.UUID, *, prefix: str, after: str | None,
                     limit: int) -> list[SnapshotFile]:
    """File metadata (no content), ordered by path, keyset-paged by ``after``."""
    cols = (SnapshotFile.path, SnapshotFile.size, SnapshotFile.sha256, SnapshotFile.content_status)
    stmt = select(*cols).where(SnapshotFile.snapshot_id == snapshot_id)
    if prefix:
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(SnapshotFile.path.like(f"{escaped}/%", escape="\\"))
    if after:
        stmt = stmt.where(SnapshotFile.path > after)
    rows = await db.execute(stmt.order_by(SnapshotFile.path).limit(limit))
    return [SnapshotFile(path=p, size=sz, sha256=h, content_status=cs) for p, sz, h, cs in rows.all()]


async def directory_exists(db: AsyncSession, snapshot_id: uuid.UUID, path: str) -> bool:
    if not path:
        return True
    return (await db.execute(select(SnapshotDirectory.id).where(
        SnapshotDirectory.snapshot_id == snapshot_id, SnapshotDirectory.path == path))).first() is not None


async def list_directory(db: AsyncSession, snapshot_id: uuid.UUID, path: str, *, after: str | None,
                         limit: int) -> tuple[list[str], list[SnapshotFile], str | None]:
    """One page of a directory: subdirectories (by path) then files (by path).

    Exact-match lookups on (snapshot_id, parent) indexes, never a scan of the whole snapshot. ``after`` is
    the opaque cursor returned by the previous page (``d:<dir path>`` or ``f:<file path>``).
    Returns (directory names, files, next cursor or None).
    """
    kind, _, last = (after or "").partition(":")
    dirs: list[str] = []
    if kind in ("", "d"):
        stmt = select(SnapshotDirectory.path).where(SnapshotDirectory.snapshot_id == snapshot_id,
                                                    SnapshotDirectory.parent == path)
        if kind == "d":
            stmt = stmt.where(SnapshotDirectory.path > last)
        dirs = list((await db.execute(stmt.order_by(SnapshotDirectory.path).limit(limit + 1))).scalars())
        if len(dirs) > limit:
            dirs = dirs[:limit]
            return [d.rpartition("/")[2] for d in dirs], [], f"d:{dirs[-1]}"
    remaining = limit - len(dirs)
    stmt = select(SnapshotFile.path, SnapshotFile.size, SnapshotFile.sha256, SnapshotFile.content_status)         .where(SnapshotFile.snapshot_id == snapshot_id, SnapshotFile.parent == path)
    if kind == "f":
        stmt = stmt.where(SnapshotFile.path > last)
    rows = (await db.execute(stmt.order_by(SnapshotFile.path).limit(remaining + 1))).all()
    files = [SnapshotFile(path=p, size=sz, sha256=h, content_status=cs) for p, sz, h, cs in rows[:remaining]]
    next_cursor = f"f:{files[-1].path}" if len(rows) > remaining and files else None
    if len(rows) > remaining and not files:  # page filled exactly by directories; files follow
        next_cursor = f"d:{dirs[-1]}" if dirs else None  # dirs still hold full paths here
    return [d.rpartition("/")[2] for d in dirs], files, next_cursor


async def get_file(db: AsyncSession, snapshot_id: uuid.UUID, path: str) -> SnapshotFile | None:
    return (await db.execute(select(SnapshotFile).where(SnapshotFile.snapshot_id == snapshot_id,
                                                        SnapshotFile.path == path))).scalar_one_or_none()

