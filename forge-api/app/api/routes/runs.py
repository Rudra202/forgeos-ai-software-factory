from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from app.core.config import Settings
from app.core.errors import NotFound
from app.repositories import runs as repo
from app.schemas.runs import (
    ApprovalDecisionIn,
    ApprovalRecordOut,
    RejectionIn,
    RunCreate,
    RunDetailOut,
    RunEventOut,
    RunSummaryOut,
    StepOut,
)
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import runs as service
from app.services.runs import RUN_NOT_FOUND
from app.services.tenancy import project_access

router = APIRouter(tags=["runs"])


async def _detail(db, run, role: str, settings: Settings) -> RunDetailOut:
    steps = await repo.list_steps(db, run.id)
    step_keys = {s.id: s.step_key for s in steps}
    approvals = [
        ApprovalRecordOut(step_key=step_keys.get(a.step_run_id, "?"), decision=a.decision, comment=a.comment,
                          user_id=u.id, user_display_name=u.display_name, created_at=a.created_at)
        for a, u in await repo.list_approvals(db, run.id)
    ]
    return RunDetailOut(
        **RunSummaryOut.model_validate(run).model_dump(),
        workflow_version=run.workflow_version, current_step_index=run.current_step_index, decision=run.decision,
        cancel_requested=run.cancel_requested, role=role, retry_limit=settings.max_run_retries,
        steps=[StepOut.model_validate(s) for s in steps], approvals=approvals,
    )


@router.post("/projects/{project_id}/runs", response_model=RunDetailOut, status_code=status.HTTP_201_CREATED)
async def start_run(project_id: uuid.UUID, body: RunCreate, request: Request, user: CurrentUser, db: DB,
                    client: Client, settings: AppSettings) -> RunDetailOut:
    selection = request.app.state.provider_selection
    run = await service.start_run(
        db, user, project_id, workflow_key=body.workflow_key, task=body.task, dispatcher=request.app.state.dispatcher,
        provider_name=selection.active, provider_simulated=selection.simulated, ip=client.ip,
        settings=settings,
    )
    access = await service.run_access(db, user, run.id)
    return await _detail(db, access.run, access.role, settings)


@router.get("/projects/{project_id}/runs", response_model=list[RunSummaryOut])
async def list_runs(
    project_id: uuid.UUID, user: CurrentUser, db: DB,
    before: Annotated[uuid.UUID | None, Query(description="Id of the last run on the previous page")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[RunSummaryOut]:
    await project_access(db, user, project_id)
    runs = await repo.list_runs_for_project(db, project_id, limit=limit, before=before)
    if runs is None:
        raise NotFound(RUN_NOT_FOUND)
    return [RunSummaryOut.model_validate(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def get_run(run_id: uuid.UUID, user: CurrentUser, db: DB, settings: AppSettings) -> RunDetailOut:
    access = await service.run_access(db, user, run_id)
    return await _detail(db, access.run, access.role, settings)


@router.get("/runs/{run_id}/steps/{step_key}", response_model=StepOut)
async def get_step(run_id: uuid.UUID, step_key: str, user: CurrentUser, db: DB) -> StepOut:
    access = await service.run_access(db, user, run_id)
    step = next((s for s in await repo.list_steps(db, access.run.id) if s.step_key == step_key), None)
    if step is None:
        raise NotFound("Step not found")
    return StepOut.model_validate(step)


@router.get("/runs/{run_id}/events", response_model=list[RunEventOut])
async def list_events(
    run_id: uuid.UUID, user: CurrentUser, db: DB,
    after: Annotated[int, Query(ge=0, description="Return events with id greater than this")] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[RunEventOut]:
    access = await service.run_access(db, user, run_id)
    return [RunEventOut.model_validate(e) for e in await repo.list_events(db, access.run.id, after, limit)]


@router.post("/runs/{run_id}/approve", response_model=RunDetailOut)
async def approve(run_id: uuid.UUID, body: ApprovalDecisionIn, request: Request, user: CurrentUser, db: DB,
                  client: Client, settings: AppSettings) -> RunDetailOut:
    run = await service.decide(db, user, run_id, step_key=body.step_key, approve=True, comment=body.comment,
                               dispatcher=request.app.state.dispatcher, ip=client.ip,
                               settings=settings)
    return await _detail(db, run, (await service.run_access(db, user, run.id)).role, settings)


@router.post("/runs/{run_id}/reject", response_model=RunDetailOut)
async def reject(run_id: uuid.UUID, body: RejectionIn, request: Request, user: CurrentUser, db: DB,
                 client: Client, settings: AppSettings) -> RunDetailOut:
    run = await service.decide(db, user, run_id, step_key=body.step_key, approve=False, comment=body.comment,
                               dispatcher=request.app.state.dispatcher, ip=client.ip,
                               settings=settings)
    return await _detail(db, run, (await service.run_access(db, user, run.id)).role, settings)


@router.post("/runs/{run_id}/retry", response_model=RunDetailOut)
async def retry(run_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                settings: AppSettings) -> RunDetailOut:
    run = await service.retry(db, user, run_id, dispatcher=request.app.state.dispatcher, ip=client.ip,
                              settings=settings)
    return await _detail(db, run, (await service.run_access(db, user, run.id)).role, settings)


@router.post("/runs/{run_id}/cancel", response_model=RunDetailOut)
async def cancel(run_id: uuid.UUID, user: CurrentUser, db: DB, client: Client,
                 settings: AppSettings) -> RunDetailOut:
    run = await service.cancel(db, user, run_id, ip=client.ip)
    return await _detail(db, run, (await service.run_access(db, user, run.id)).role, settings)
