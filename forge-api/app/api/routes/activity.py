"""Read-only cross-project views (membership-scoped): the run feed and per-agent activity from workflow runs."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.core.errors import DomainError
from app.schemas.activity import AgentActivityOut, RunFeedItemOut
from app.schemas.runs import RunSummaryOut
from app.security.deps import DB, CurrentUser
from app.services import activity as service
from app.services import catalog

router = APIRouter(tags=["activity"])


class _Unprocessable(DomainError):
    status_code = 422


@router.get("/runs", response_model=list[RunFeedItemOut])
async def run_feed(user: CurrentUser, db: DB, status: Annotated[str | None, Query(max_length=200)] = None,
                   limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   before: Annotated[uuid.UUID | None, Query()] = None) -> list[RunFeedItemOut]:
    statuses = None
    if status:
        statuses = tuple(dict.fromkeys(s.strip() for s in status.split(",") if s.strip()))
        unknown = [s for s in statuses if s not in service.RUN_STATUSES]
        if unknown:
            raise _Unprocessable(f"Unknown run status: {unknown[0][:30]}")
    rows = await service.run_feed(db, user, statuses=statuses, limit=limit, before=before)
    return [RunFeedItemOut(**RunSummaryOut.model_validate(r["run"]).model_dump(), project_name=r["project_name"],
                           workspace_id=r["workspace_id"], workspace_name=r["workspace_name"],
                           current_step=r["current_step"]) for r in rows]


@router.get("/agents/activity", response_model=AgentActivityOut)
async def agent_activity(request: Request, user: CurrentUser, db: DB,
                         days: Annotated[int, Query(ge=1, le=30)] = 7) -> AgentActivityOut:
    keys = [a.key for a in catalog.list_agents(request.app.state.registries)]
    return AgentActivityOut.model_validate(await service.agent_activity(db, user, agent_keys=keys, days=days))
