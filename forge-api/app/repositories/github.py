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


async def get_project_repository(db: AsyncSession, project_id: uuid.UUID) -> ProjectRepository | None:
    """Caller must already have verified project access."""
    return (await db.execute(select(ProjectRepository).where(ProjectRepository.project_id == project_id))).scalar_one_or_none()


async def list_snapshots(db: AsyncSession, project_repository_id: uuid.UUID, limit: int = 50) -> list[RepositorySnapshot]:
    rows = await db.execute(select(RepositorySnapshot).where(RepositorySnapshot.project_repository_id == project_repository_id)
                            .order_by(RepositorySnapshot.created_at.desc(), RepositorySnapshot.id.desc()).limit(limit))
    return list(rows.scalars())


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


async def all_file_metadata(db: AsyncSession, snapshot_id: uuid.UUID) -> list[tuple[str, int, str, str]]:
    rows = await db.execute(select(SnapshotFile.path, SnapshotFile.size, SnapshotFile.sha256, SnapshotFile.content_status)
                            .where(SnapshotFile.snapshot_id == snapshot_id))
    return [tuple(r) for r in rows.all()]


async def get_file(db: AsyncSession, snapshot_id: uuid.UUID, path: str) -> SnapshotFile | None:
    return (await db.execute(select(SnapshotFile).where(SnapshotFile.snapshot_id == snapshot_id,
                                                        SnapshotFile.path == path))).scalar_one_or_none()

