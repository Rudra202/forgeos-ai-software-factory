"""Engineering task endpoints (all under /api/v1; mutations need the CSRF header). Nothing here applies a patch."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status

from app.models import EngineeringTask, TaskPlanVersion
from app.schemas.engineering import (
    ApprovalOut,
    Decision,
    DiffOut,
    FindingOut,
    FindingPageOut,
    HistoryOut,
    JobOut,
    RetryRequest,
    ReviewRequest,
    PatchFileOut,
    PatchOut,
    PatchRequest,
    PatchRevision,
    PatchSummaryOut,
    PlanOut,
    PlanRequest,
    PlanSummaryOut,
    Rejection,
    RequirementOut,
    RevisionOut,
    StepOut,
    TaskCreate,
    TaskOut,
    TaskSummaryOut,
    TaskUpdate,
    ValidationOut,
)
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import engineering as service

from app.services import ai_providers


def _selection(request: Request, body: Any) -> dict[str, Any] | None:
    sel = body.selection() if body is not None else None
    return ai_providers.validate_selection(getattr(request.app.state, "provider_pool", None), sel)


router = APIRouter(tags=["engineering"])
T = "/engineering-tasks/{task_id}"


def _wake(request: Request):
    worker = request.app.state.engineering_worker
    return worker.wake if worker is not None else (lambda: None)


async def _task_out(db, user, task_id: uuid.UUID) -> TaskOut:
    d = await service.task_detail(db, user, task_id)
    t: EngineeringTask = d["task"]
    return TaskOut.model_validate({**{c: getattr(t, c) for c in TaskOut.model_fields if hasattr(t, c)},
                                   "role": d["role"], "project_status": d["project_status"],
                                   "snapshot_available": d["snapshot_available"],
                                   "active_job": d["active_job"], "latest_job": d["latest_job"], "decision": d["decision"]})


def _plan_summary(p: TaskPlanVersion, current: int | None) -> dict:
    return {"version": p.version, "snapshot_id": p.snapshot_id, "commit_sha": p.commit_sha, "task_version": p.task_version,
            "engine_version": p.engine_version, "created_at": p.created_at, "current": p.version == current,
            "file_changes": len((p.plan or {}).get("file_changes", [])),
            "requirements": len((p.understanding or {}).get("functional", []))}


@router.post("/projects/{project_id}/engineering-tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(project_id: uuid.UUID, body: TaskCreate, response: Response, user: CurrentUser, db: DB,
                      client: Client, settings: AppSettings) -> TaskOut:
    task, created = await service.create_task(db, user, project_id, title=body.title, description=body.description,
                                              client_request_id=body.client_request_id, settings=settings, ip=client.ip)
    if not created:
        response.status_code = status.HTTP_200_OK
    return await _task_out(db, user, task.id)


@router.get("/projects/{project_id}/engineering-tasks", response_model=list[TaskSummaryOut])
async def list_tasks(project_id: uuid.UUID, user: CurrentUser, db: DB, before: Annotated[uuid.UUID | None, Query()] = None,
                     limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[TaskSummaryOut]:
    return [TaskSummaryOut.model_validate(t) for t in await service.list_tasks(db, user, project_id, before=before, limit=limit)]


@router.get(T, response_model=TaskOut)
async def get_task(task_id: uuid.UUID, user: CurrentUser, db: DB) -> TaskOut:
    return await _task_out(db, user, task_id)


@router.patch(T, response_model=TaskOut)
async def update_task(task_id: uuid.UUID, body: TaskUpdate, user: CurrentUser, db: DB, client: Client) -> TaskOut:
    await service.update_task(db, user, task_id, title=body.title, description=body.description,
                              expected_version=body.expected_version, ip=client.ip)
    return await _task_out(db, user, task_id)


@router.post(T + "/plans", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def request_plan(task_id: uuid.UUID, body: PlanRequest, request: Request, response: Response, user: CurrentUser,
                       db: DB, client: Client, settings: AppSettings) -> JobOut:
    job, created = await service.request_plan(db, user, task_id, expected_version=body.expected_version,
                                              client_request_id=body.client_request_id, settings=settings, ip=client.ip,
                                              wake=_wake(request), selection=_selection(request, body))
    if not created:
        response.status_code = status.HTTP_200_OK
    return JobOut.model_validate(job)


@router.get(T + "/plans", response_model=list[PlanSummaryOut])
async def list_plans(task_id: uuid.UUID, user: CurrentUser, db: DB,
                     limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[PlanSummaryOut]:
    access, rows = await service.list_plans(db, user, task_id, limit=limit)
    return [PlanSummaryOut.model_validate(_plan_summary(p, access.task.current_plan_version)) for p in rows]


@router.get(T + "/plans/{version}", response_model=PlanOut)
async def get_plan(task_id: uuid.UUID, version: int, user: CurrentUser, db: DB) -> PlanOut:
    d = await service.plan_detail(db, user, task_id, version)
    p: TaskPlanVersion = d["plan"]
    plan, u = p.plan or {}, p.understanding or {}
    return PlanOut.model_validate({
        **_plan_summary(p, d["access"].task.current_plan_version), "summary": u.get("summary", ""),
        "requirements_list": [RequirementOut.model_validate(r) for r in d["requirements"]],
        "steps": [StepOut.model_validate(s) for s in d["steps"]], "relevant_files": u.get("relevant_files", []),
        "file_changes_list": plan.get("file_changes", []), "rejected_paths": plan.get("rejected_paths", []),
        "test_requirements": plan.get("test_requirements", []), "plan_review": p.plan_review or []})


@router.post(T + "/patches", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def request_patch(task_id: uuid.UUID, body: PatchRequest, request: Request, response: Response, user: CurrentUser,
                        db: DB, client: Client, settings: AppSettings) -> JobOut:
    job, created = await service.request_patch(db, user, task_id, plan_version=body.plan_version,
                                               client_request_id=body.client_request_id, settings=settings, ip=client.ip,
                                               wake=_wake(request), selection=_selection(request, body))
    if not created:
        response.status_code = status.HTTP_200_OK
    return JobOut.model_validate(job)


@router.get(T + "/patches", response_model=list[PatchSummaryOut])
async def list_patches(task_id: uuid.UUID, user: CurrentUser, db: DB,
                       limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[PatchSummaryOut]:
    access, rows = await service.list_patches(db, user, task_id, limit=limit)
    current = access.task.current_patch_version
    return [PatchSummaryOut.model_validate({**{c: getattr(p, c) for c in PatchSummaryOut.model_fields if hasattr(p, c)},
                                            "current": p.version == current, "file_count": n, "additions": a,
                                            "deletions": d}) for p, n, a, d in rows]


@router.get(T + "/patches/{version}", response_model=PatchOut)
async def get_patch(task_id: uuid.UUID, version: int, user: CurrentUser, db: DB) -> PatchOut:
    d = await service.patch_detail(db, user, task_id, version)
    p = d["patch"]
    files = [PatchFileOut.model_validate({**{c: getattr(f, c) for c in PatchFileOut.model_fields if hasattr(f, c)},
                                          "diff": f.diff[:service.DIFF_PREVIEW_CHARS],
                                          "diff_truncated": len(f.diff) > service.DIFF_PREVIEW_CHARS}) for f in d["files"]]
    return PatchOut.model_validate({
        **{c: getattr(p, c) for c in PatchOut.model_fields if hasattr(p, c)}, "plan_version": d["plan_version"],
        "current": p.version == d["access"].task.current_patch_version, "file_count": len(files),
        "additions": sum(f.additions for f in files), "deletions": sum(f.deletions for f in files), "files": files,
        "validation": [ValidationOut.model_validate(v) for v in d["validation"]], "review_counts": d["review_counts"],
        "freshness": d["freshness"]})


@router.get(T + "/patches/{version}/diff", response_model=DiffOut)
async def get_diff(task_id: uuid.UUID, version: int, user: CurrentUser, db: DB,
                   path: Annotated[str, Query(min_length=1, max_length=1024)]) -> DiffOut:
    row, truncated = await service.patch_diff(db, user, task_id, version, path)
    return DiffOut(path=row.path, change_type=row.change_type, diff=row.diff[:service.DIFF_MAX_CHARS], truncated=truncated,
                   new_content=row.new_content)


@router.post(T + "/patches/{version}/revisions", response_model=RevisionOut, status_code=status.HTTP_201_CREATED)
async def revise_patch(task_id: uuid.UUID, version: int, body: PatchRevision, request: Request, user: CurrentUser, db: DB,
                       client: Client, settings: AppSettings) -> RevisionOut:
    patch, job = await service.revise_patch(db, user, task_id, version, files=[f.model_dump() for f in body.files],
                                            maker=request.app.state.sync_maker, settings=settings, ip=client.ip,
                                            wake=_wake(request))
    return RevisionOut(patch_version=patch.version, job=JobOut.model_validate(job))


@router.get(T + "/patches/{version}/review", response_model=FindingPageOut)
async def get_review(task_id: uuid.UUID, version: int, user: CurrentUser, db: DB,
                     after: Annotated[int | None, Query(ge=-1)] = None,
                     limit: Annotated[int, Query(ge=1, le=200)] = 100) -> FindingPageOut:
    _access, rows = await service.review_findings(db, user, task_id, version, after=after, limit=limit + 1)
    page = rows[:limit]
    return FindingPageOut(findings=[FindingOut.model_validate(f) for f in page],
                          next_after=page[-1].position if len(rows) > limit else None)


@router.post(T + "/patches/{version}/review", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def rerun_review(task_id: uuid.UUID, version: int, request: Request, response: Response, user: CurrentUser, db: DB,
                       client: Client, settings: AppSettings, body: ReviewRequest | None = None) -> JobOut:
    job, created = await service.request_review(db, user, task_id, version, settings=settings, ip=client.ip,
                                                wake=_wake(request), selection=_selection(request, body))
    if not created:
        response.status_code = status.HTTP_200_OK
    return JobOut.model_validate(job)


@router.get(T + "/patches/{version}/validation", response_model=list[ValidationOut])
async def get_validation(task_id: uuid.UUID, version: int, user: CurrentUser, db: DB) -> list[ValidationOut]:
    d = await service.patch_detail(db, user, task_id, version)
    return [ValidationOut.model_validate(v) for v in d["validation"]]


@router.post(T + "/approve", response_model=ApprovalOut)
async def approve(task_id: uuid.UUID, body: Decision, user: CurrentUser, db: DB, client: Client) -> ApprovalOut:
    record = await service.decide(db, user, task_id, decision="approved", plan_version=body.plan_version,
                                  patch_version=body.patch_version, comment=body.comment, ip=client.ip)
    return ApprovalOut.model_validate(record)


@router.post(T + "/reject", response_model=ApprovalOut)
async def reject(task_id: uuid.UUID, body: Rejection, user: CurrentUser, db: DB, client: Client) -> ApprovalOut:
    record = await service.decide(db, user, task_id, decision="rejected", plan_version=body.plan_version,
                                  patch_version=body.patch_version, comment=body.comment, ip=client.ip)
    return ApprovalOut.model_validate(record)


@router.post(T + "/cancel", response_model=TaskOut)
async def cancel(task_id: uuid.UUID, user: CurrentUser, db: DB, client: Client) -> TaskOut:
    await service.cancel_task(db, user, task_id, ip=client.ip)
    return await _task_out(db, user, task_id)


@router.post(T + "/jobs/{job_id}/retry", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_job(task_id: uuid.UUID, job_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                    settings: AppSettings, body: RetryRequest | None = None) -> JobOut:
    job = await service.retry_job(db, user, task_id, job_id, settings=settings, ip=client.ip, wake=_wake(request),
                                  selection=_selection(request, body))
    return JobOut.model_validate(job)


@router.get(T + "/history", response_model=HistoryOut)
async def get_history(task_id: uuid.UUID, user: CurrentUser, db: DB, before: Annotated[int | None, Query(ge=1)] = None,
                      limit: Annotated[int, Query(ge=1, le=200)] = 50) -> HistoryOut:
    return HistoryOut.model_validate(await service.history(db, user, task_id, before=before, limit=limit))
