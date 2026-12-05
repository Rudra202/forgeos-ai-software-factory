"""Membership-scoped data access: the tenant-isolation layer.

Every function that returns workspace or project data takes the *acting user's id* and joins through
``workspace_members``. There is deliberately no "get project by id" without a user: a resource the
user is not a member of is indistinguishable from one that doesn't exist.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, User, Workspace, WorkspaceMember


@dataclass(frozen=True)
class WorkspaceAccess:
    workspace: Workspace
    role: str


@dataclass(frozen=True)
class ProjectAccess:
    project: Project
    role: str


async def get_workspace_for_user(db: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID) -> WorkspaceAccess | None:
    row = (
        await db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(Workspace.id == workspace_id, WorkspaceMember.user_id == user_id)
        )
    ).first()
    return WorkspaceAccess(row[0], row[1]) if row else None


async def list_workspaces_for_user(db: AsyncSession, user_id: uuid.UUID) -> list[tuple[Workspace, str, int]]:
    project_counts = (
        select(Project.workspace_id, func.count(Project.id).label("n")).group_by(Project.workspace_id).subquery()
    )
    rows = await db.execute(
        select(Workspace, WorkspaceMember.role, func.coalesce(project_counts.c.n, 0))
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .outerjoin(project_counts, project_counts.c.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id)
        .order_by(Workspace.created_at)
    )
    return [(w, role, int(n)) for w, role, n in rows.all()]


async def get_project_for_user(db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectAccess | None:
    row = (
        await db.execute(
            select(Project, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
            .where(Project.id == project_id, WorkspaceMember.user_id == user_id)
        )
    ).first()
    return ProjectAccess(row[0], row[1]) if row else None


async def list_projects_for_user(db: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID) -> list[Project]:
    rows = await db.execute(
        select(Project)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
        .where(Project.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)
        .order_by(Project.created_at)
    )
    return list(rows.scalars().all())


async def list_members(db: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[User, str]]:
    """Caller must already have verified membership via ``get_workspace_for_user``."""
    rows = await db.execute(
        select(User, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at)
    )
    return [(u, r) for u, r in rows.all()]


async def get_membership(db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMember | None:
    return await db.get(WorkspaceMember, (workspace_id, user_id))
