"""Run admission control: active-run quotas, plus the reserved spend-control interface.

A run is *active* while ``queued`` or ``running``; paused (waiting for approval) and finished runs don't
count. Starting a run, retrying one and approving a step that re-queues one all pass through
``admit``, so none of them can bypass a quota.

Quotas (all configurable, see ``Settings``): per project, per workspace, per user (the run's creator)
and global. Concurrency: ``admit`` takes the ``RUN_ADMISSION`` advisory lock and holds it until the
caller commits, so admissions are serialised across every project and API process and simultaneous
requests cannot all slip under a limit. Callers must already hold their row locks (project, then run).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import locks
from app.core.config import Settings
from app.core.errors import TooManyRequests
from app.models import Project, WorkflowRun

ACTIVE_STATUSES = ("queued", "running")
RETRY_AFTER_SECONDS = 30


@dataclass(frozen=True)
class Admission:
    """What is about to be (re-)queued."""

    project_id: uuid.UUID
    workspace_id: uuid.UUID
    #: Who the run is charged to: its creator (None if that user no longer exists).
    user_id: uuid.UUID | None


class SpendGuard(Protocol):
    """Reserved interface for future spend control (budgets, per-tenant cost caps).

    Not implemented: ForgeOS has no billing, and the default provider is the free, labelled mock.
    ``check`` should raise a ``DomainError`` (e.g. ``TooManyRequests``) to refuse admission.
    """

    async def check(self, db: AsyncSession, admission: Admission) -> None: ...


class NoSpendLimit:
    """Default ``SpendGuard``: admits everything. Replace before enabling paid providers for untrusted users."""

    async def check(self, db: AsyncSession, admission: Admission) -> None:
        return None


async def admit(db: AsyncSession, admission: Admission, settings: Settings,
                spend: SpendGuard | None = None) -> None:
    """Raise ``TooManyRequests`` if queueing one more run would exceed any quota."""
    await locks.advisory_xact_lock(db, locks.RUN_ADMISSION)
    active = WorkflowRun.status.in_(ACTIVE_STATUSES)
    in_project = WorkflowRun.project_id == admission.project_id
    in_workspace = Project.workspace_id == admission.workspace_id
    by_user = WorkflowRun.created_by == admission.user_id if admission.user_id is not None else None
    columns = [
        func.count().filter(in_project),
        func.count().filter(in_workspace),
        func.count().filter(by_user) if by_user is not None else literal(0),
        func.count(),
    ]
    project_n, workspace_n, user_n, global_n = (await db.execute(
        select(*columns).select_from(WorkflowRun).join(Project, Project.id == WorkflowRun.project_id).where(active)
    )).one()

    checks = (
        (project_n, settings.max_active_runs_per_project, "This project already has {n} workflow runs queued or "
         "running (limit {limit}). Wait for one to finish or cancel one."),
        (workspace_n, settings.max_active_runs_per_workspace, "This workspace already has {n} workflow runs queued "
         "or running (limit {limit}). Wait for one to finish or cancel one."),
        (user_n, settings.max_active_runs_per_user, "The run's creator already has {n} workflow runs queued or "
         "running (limit {limit}). Wait for one to finish or cancel one."),
        (global_n, settings.max_active_runs_global, "ForgeOS is at its limit of {limit} active workflow runs. "
         "Try again shortly."),
    )
    for n, limit, message in checks:
        if n >= limit:
            raise TooManyRequests(message.format(n=n, limit=limit), retry_after=RETRY_AFTER_SECONDS)
    await (spend or NoSpendLimit()).check(db, admission)
