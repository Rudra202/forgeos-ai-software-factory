"""Operational status for signed-in users: worker liveness, integrations, sandbox, provider and queue depth.

Queue counts are limited to the caller's own workspaces (no cross-tenant activity is revealed). Nothing here
returns secrets, URLs with credentials, filesystem paths or host configuration.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    EngineeringJob,
    EngineeringTask,
    ExecutionJob,
    Project,
    ProjectRepository,
    RepositoryAnalysis,
    RepositorySnapshot,
    User,
    WorkflowRun,
    WorkspaceMember,
)


def _worker(w: Any) -> dict[str, Any]:
    if w is None:
        return {"configured": False, "alive_threads": 0}
    threads = getattr(w, "_threads", [])
    return {"configured": True, "alive_threads": sum(1 for t in threads if t.is_alive()), "threads": len(threads)}


async def platform_status(db: AsyncSession, user: User, app: FastAPI) -> dict[str, Any]:
    st = app.state
    try:
        await db.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001
        database = "unavailable"
    member = select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
    projects = select(Project.id).where(Project.workspace_id.in_(member))
    active = ("queued", "running")

    async def count(stmt) -> dict[str, int]:
        return {k: int(v) for k, v in (await db.execute(stmt)).all()}

    queues = {
        "runs": await count(select(WorkflowRun.status, func.count()).where(
            WorkflowRun.project_id.in_(projects), WorkflowRun.status.in_(active)).group_by(WorkflowRun.status)),
        "ingestion": await count(select(RepositorySnapshot.status, func.count())
                                 .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
                                 .where(ProjectRepository.project_id.in_(projects),
                                        RepositorySnapshot.status.in_(("queued", "ingesting")))
                                 .group_by(RepositorySnapshot.status)),
        "analysis": await count(select(RepositoryAnalysis.status, func.count()).where(
            RepositoryAnalysis.project_id.in_(projects), RepositoryAnalysis.status.in_(active))
            .group_by(RepositoryAnalysis.status)),
        "engineering": await count(select(EngineeringJob.status, func.count())
                                   .join(EngineeringTask, EngineeringTask.id == EngineeringJob.task_id)
                                   .where(EngineeringTask.project_id.in_(projects), EngineeringJob.status.in_(active))
                                   .group_by(EngineeringJob.status)),
        "execution": await count(select(ExecutionJob.status, func.count()).where(
            ExecutionJob.workspace_id.in_(member), ExecutionJob.status.in_(active)).group_by(ExecutionJob.status)),
    }
    await db.commit()
    caps = st.sandbox_provider.capabilities()
    return {
        "database": database,
        "workers": {"runs": _worker(st.dispatcher), "ingestion": _worker(st.ingestion_worker),
                    "analysis": _worker(st.analysis_worker), "engineering": _worker(st.engineering_worker),
                    "execution": _worker(st.execution_worker)},
        "queues": queues,
        "github": {"mode": st.github.selection.mode, "enabled": bool(st.github.enabled),
                   "simulated": bool(st.github.selection.simulated)},
        "sandbox": {"provider": caps.provider, "can_execute": caps.can_execute, "reason": caps.reason},
        "llm": {"provider": st.provider_selection.active, "requested": st.provider_selection.requested,
                "simulated": st.provider_selection.simulated, "fallback_reason": st.provider_selection.fallback_reason,
                "model": getattr(st.provider_selection.provider, "model", None),
                "patch_generation": bool(st.settings.engineering_use_llm)},
        "single_process": True,
    }
