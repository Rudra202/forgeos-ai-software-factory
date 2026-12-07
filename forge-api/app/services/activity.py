"""Cross-project, read-only views for the dashboard, workflows and agents pages.

Tenant isolation: every query is restricted to projects in workspaces the caller is a member of (joined through
``workspace_members``), exactly like ``status.platform_status``. Nothing here writes, and nothing is invented: agent
activity is derived only from workflow-run steps (``step_runs``). Agents that work inside repository-analysis or
engineering jobs are not tracked per agent, which the response states (``source = "workflow_runs"``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.models import Project, StepRun, User, WorkflowRun, Workspace, WorkspaceMember

RUN_STATUSES = ("queued", "running", "waiting_for_approval", "completed", "failed", "cancelled", "rejected")
LIVE_RUN = ("queued", "running", "waiting_for_approval")
ACTIVE_STEP = ("running", "awaiting_approval")
UNFINISHED_STEP = ("pending", "running", "awaiting_approval")


def _member_workspaces(user: User):
    return select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)


async def run_feed(db: AsyncSession, user: User, *, statuses: tuple[str, ...] | None, limit: int,
                   before: uuid.UUID | None) -> list[dict[str, Any]]:
    member = _member_workspaces(user)
    step = select(StepRun).subquery()
    stmt = (select(WorkflowRun, Project.name, Workspace.id, Workspace.name, step.c.step_key, step.c.title,
                   step.c.agent_key, step.c.status)
            .join(Project, Project.id == WorkflowRun.project_id)
            .join(Workspace, Workspace.id == Project.workspace_id)
            # The live step: the one running or awaiting approval. (While waiting, current_step_index already points
            # at the NEXT step, so it can't be used for that.) A queued run's next step is at current_step_index.
            .outerjoin(step, and_(step.c.run_id == WorkflowRun.id, WorkflowRun.status.in_(LIVE_RUN),
                                  or_(step.c.status.in_(ACTIVE_STEP),
                                      and_(WorkflowRun.status == "queued",
                                           step.c.position == WorkflowRun.current_step_index))))
            .where(Project.workspace_id.in_(member)))
    if statuses:
        stmt = stmt.where(WorkflowRun.status.in_(statuses))
    if before is not None:
        cursor = (await db.execute(select(WorkflowRun.created_at, WorkflowRun.id)
                                   .join(Project, Project.id == WorkflowRun.project_id)
                                   .where(WorkflowRun.id == before, Project.workspace_id.in_(member)))).first()
        if cursor is None:
            raise NotFound("Run not found")
        stmt = stmt.where((WorkflowRun.created_at < cursor[0])
                          | ((WorkflowRun.created_at == cursor[0]) & (WorkflowRun.id < cursor[1])))
    rows = (await db.execute(stmt.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()).limit(limit))).all()
    out = []
    for run, project_name, workspace_id, workspace_name, s_key, s_title, s_agent, s_status in rows:
        out.append({"run": run, "project_name": project_name, "workspace_id": workspace_id,
                    "workspace_name": workspace_name,
                    "current_step": ({"step_key": s_key, "title": s_title, "agent_key": s_agent, "status": s_status}
                                     if s_key is not None else None)})
    return out


async def agent_activity(db: AsyncSession, user: User, *, agent_keys: list[str], days: int) -> dict[str, Any]:
    member = _member_workspaces(user)
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    scoped = (select(StepRun, WorkflowRun, Project.name)
              .join(WorkflowRun, WorkflowRun.id == StepRun.run_id)
              .join(Project, Project.id == WorkflowRun.project_id)
              .where(Project.workspace_id.in_(member)))

    active: dict[str, list[dict[str, Any]]] = {}
    for s, run, project_name in (await db.execute(
            scoped.where(StepRun.status.in_(ACTIVE_STEP), WorkflowRun.status.in_(LIVE_RUN))
            .order_by(StepRun.started_at.desc().nulls_last()).limit(500))).all():
        active.setdefault(s.agent_key, []).append({
            "run_id": run.id, "project_id": run.project_id, "project_name": project_name,
            "workflow_key": run.workflow_key, "step_key": s.step_key, "step_title": s.title,
            "status": s.status, "since": s.started_at})

    counted = (select(StepRun.agent_key, StepRun.status, func.count())
               .join(WorkflowRun, WorkflowRun.id == StepRun.run_id)
               .join(Project, Project.id == WorkflowRun.project_id)
               .where(Project.workspace_id.in_(member), StepRun.status.not_in(UNFINISHED_STEP),
                      func.coalesce(StepRun.finished_at, WorkflowRun.finished_at, WorkflowRun.created_at) >= since)
               .group_by(StepRun.agent_key, StepRun.status))
    counts: dict[str, dict[str, int]] = {}
    for agent_key, status, n in (await db.execute(counted)).all():
        counts.setdefault(agent_key, {})[status] = int(n)

    last_q = (select(StepRun.agent_key, func.max(func.coalesce(StepRun.finished_at, StepRun.started_at)))
              .join(WorkflowRun, WorkflowRun.id == StepRun.run_id)
              .join(Project, Project.id == WorkflowRun.project_id)
              .where(Project.workspace_id.in_(member)).group_by(StepRun.agent_key))
    last = {k: v for k, v in (await db.execute(last_q)).all()}
    await db.commit()

    return {"window_days": days, "source": "workflow_runs", "generated_at": now,
            "agents": [{"agent_key": key, "active": active.get(key, []), "counts": counts.get(key, {}),
                        "last_activity_at": last.get(key)} for key in agent_keys]}
