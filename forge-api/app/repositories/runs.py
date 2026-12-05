"""Membership-scoped access to workflow runs. A run is reachable only through its project's workspace."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Approval, Project, RunEvent, StepRun, User, WorkflowRun, WorkspaceMember


@dataclass(frozen=True)
class RunAccess:
    run: WorkflowRun
    role: str


async def get_run_for_user(
    db: AsyncSession, user_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False
) -> RunAccess | None:
    stmt = (
        select(WorkflowRun, WorkspaceMember.role)
        .join(Project, Project.id == WorkflowRun.project_id)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
        .where(WorkflowRun.id == run_id, WorkspaceMember.user_id == user_id)
    )
    if lock:
        # populate_existing: an earlier unlocked read in this session must not leave stale attributes.
        stmt = stmt.with_for_update(of=WorkflowRun).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).first()
    return RunAccess(row[0], row[1]) if row else None


async def list_runs_for_project(
    db: AsyncSession, project_id: uuid.UUID, *, limit: int = 50, before: uuid.UUID | None = None
) -> list[WorkflowRun] | None:
    """Newest first, keyset-paged by ``(created_at, id)``. Caller must already have verified project access.

    ``before`` is the id of the last run of the previous page; returns None if it is not a run of this project
    (so a cursor can never reveal anything about another project's runs).
    """
    stmt = select(WorkflowRun).where(WorkflowRun.project_id == project_id)
    if before is not None:
        cursor = (await db.execute(
            select(WorkflowRun.created_at, WorkflowRun.id)
            .where(WorkflowRun.id == before, WorkflowRun.project_id == project_id)
        )).first()
        if cursor is None:
            return None
        stmt = stmt.where(tuple_(WorkflowRun.created_at, WorkflowRun.id) < tuple_(cursor.created_at, cursor.id))
    rows = await db.execute(stmt.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()).limit(limit))
    return list(rows.scalars())


async def list_steps(db: AsyncSession, run_id: uuid.UUID) -> list[StepRun]:
    rows = await db.execute(select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.position))
    return list(rows.scalars())


async def list_approvals(db: AsyncSession, run_id: uuid.UUID) -> list[tuple[Approval, User]]:
    rows = await db.execute(
        select(Approval, User).join(User, User.id == Approval.user_id)
        .where(Approval.run_id == run_id).order_by(Approval.created_at)
    )
    return [(a, u) for a, u in rows.all()]


async def list_events(db: AsyncSession, run_id: uuid.UUID, after: int, limit: int) -> list[RunEvent]:
    rows = await db.execute(
        select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.id > after).order_by(RunEvent.id).limit(limit)
    )
    return list(rows.scalars())
