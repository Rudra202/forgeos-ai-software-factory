"""Execution and patch application endpoints (all under /api/v1; mutations need the CSRF header).

Approval (``/engineering-tasks/{id}/approve``) never applies anything. Applying is this separate, explicit request,
which must name the patch version and fingerprint being applied, and only ever writes a ForgeOS working copy.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from forge_control.execution.sandbox import COMMAND_TEMPLATES, ENV_ALLOWLIST

from app.schemas.execution import (
    AppliedFileOut,
    ApplicationCreatedOut,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationRequest,
    CapabilitiesOut,
    ExecutionJobOut,
    ExecutionRequest,
    LogOut,
    LogPageOut,
    PolicyIn,
    PolicyOut,
    RollbackCreatedOut,
    RollbackOut,
    RollbackRequest,
    WorkingCopyFileContentOut,
    WorkingCopyFileOut,
    WorkingCopyOut,
)
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import execution as service

router = APIRouter(tags=["execution"])
T = "/engineering-tasks/{task_id}"


def _wake(request: Request):
    worker = request.app.state.execution_worker
    return worker.wake if worker is not None else (lambda: None)


def _caps(request: Request) -> CapabilitiesOut:
    caps = request.app.state.sandbox_provider.capabilities()
    d = caps.to_dict()
    return CapabilitiesOut(provider=d["provider"], available=d["available"], validated=d["validated"],
                           can_execute=d["can_execute"], reason=d["reason"], isolation=d["isolation"],
                           required_isolation=d["required_isolation"], static_validation_only=not d["can_execute"])


def _policy_out(policy, version: int) -> PolicyOut:
    d = policy.to_dict()
    return PolicyOut(version=version, commands=d["commands"], available_commands=sorted(COMMAND_TEMPLATES),
                     limits=d["limits"], disk_mb=d["disk_mb"], max_log_bytes=d["max_log_bytes"], network=d["network"],
                     env=d["env"], allowed_env=sorted(ENV_ALLOWLIST), dependencies=d["dependencies"])


@router.get("/execution/capabilities", response_model=CapabilitiesOut)
async def capabilities(request: Request, user: CurrentUser) -> CapabilitiesOut:
    return _caps(request)


@router.get("/projects/{project_id}/execution-policy", response_model=PolicyOut)
async def get_policy(project_id: uuid.UUID, user: CurrentUser, db: DB) -> PolicyOut:
    policy, version = await service.get_policy(db, user, project_id)
    return _policy_out(policy, version)


@router.put("/projects/{project_id}/execution-policy", response_model=PolicyOut)
async def put_policy(project_id: uuid.UUID, body: PolicyIn, user: CurrentUser, db: DB, client: Client) -> PolicyOut:
    data = body.model_dump()
    expected = data.pop("expected_version")
    policy, version = await service.put_policy(db, user, project_id, data=data, expected_version=expected, ip=client.ip)
    return _policy_out(policy, version)


@router.get(T + "/working-copy", response_model=WorkingCopyOut | None)
async def get_working_copy(task_id: uuid.UUID, user: CurrentUser, db: DB) -> WorkingCopyOut | None:
    d = await service.working_copy_detail(db, user, task_id)
    copy = d["copy"]
    if copy is None:
        return None
    return WorkingCopyOut(id=copy.id, snapshot_id=copy.snapshot_id, commit_sha=copy.commit_sha, status=copy.status,
                          version=copy.version, created_at=copy.created_at, updated_at=copy.updated_at,
                          files=[WorkingCopyFileOut(path=p, deleted=sha is None, sha256=sha, size=size, application_id=a)
                                 for p, sha, size, a in d["files"]],
                          active_job=ExecutionJobOut.model_validate(d["active_job"]) if d["active_job"] else None)


@router.post(T + "/working-copy", status_code=status.HTTP_201_CREATED)
async def create_working_copy(task_id: uuid.UUID, response: Response, user: CurrentUser, db: DB, client: Client) -> dict:
    copy, created = await service.create_working_copy(db, user, task_id, ip=client.ip)
    if not created:
        response.status_code = status.HTTP_200_OK
    return {"id": str(copy.id), "commit_sha": copy.commit_sha, "status": copy.status, "version": copy.version}


@router.post(T + "/working-copy/discard", status_code=status.HTTP_204_NO_CONTENT)
async def discard_working_copy(task_id: uuid.UUID, user: CurrentUser, db: DB, client: Client) -> None:
    await service.discard_working_copy(db, user, task_id, ip=client.ip)


@router.get(T + "/working-copy/file", response_model=WorkingCopyFileContentOut)
async def working_copy_file(task_id: uuid.UUID, user: CurrentUser, db: DB,
                            path: Annotated[str, Query(min_length=1, max_length=1024)]) -> WorkingCopyFileContentOut:
    return WorkingCopyFileContentOut.model_validate(await service.working_copy_file(db, user, task_id, path))


@router.post(T + "/applications", response_model=ApplicationCreatedOut, status_code=status.HTTP_202_ACCEPTED)
async def request_application(task_id: uuid.UUID, body: ApplicationRequest, request: Request, response: Response,
                              user: CurrentUser, db: DB, client: Client, settings: AppSettings) -> ApplicationCreatedOut:
    app_row, job, created = await service.request_application(
        db, user, task_id, patch_version=body.patch_version, patch_digest=body.patch_digest,
        client_request_id=body.client_request_id, settings=settings, ip=client.ip, wake=_wake(request))
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApplicationCreatedOut(application=ApplicationOut.model_validate(app_row),
                                 job=ExecutionJobOut.model_validate(job) if job else None)


@router.get(T + "/applications", response_model=list[ApplicationOut])
async def list_applications(task_id: uuid.UUID, user: CurrentUser, db: DB,
                            limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[ApplicationOut]:
    return [ApplicationOut.model_validate(a) for a in await service.list_applications(db, user, task_id, limit=limit)]


@router.get(T + "/applications/{application_id}", response_model=ApplicationDetailOut)
async def application_detail(task_id: uuid.UUID, application_id: uuid.UUID, user: CurrentUser, db: DB) -> ApplicationDetailOut:
    d = await service.application_detail(db, user, task_id, application_id)
    base = ApplicationOut.model_validate(d["application"]).model_dump()
    return ApplicationDetailOut(**base, files=[AppliedFileOut.model_validate(f) for f in d["files"]],
                                rollbacks=[RollbackOut.model_validate(r) for r in d["rollbacks"]])


@router.post(T + "/applications/{application_id}/rollback", response_model=RollbackCreatedOut,
             status_code=status.HTTP_202_ACCEPTED)
async def request_rollback(task_id: uuid.UUID, application_id: uuid.UUID, body: RollbackRequest, request: Request,
                           user: CurrentUser, db: DB, client: Client, settings: AppSettings) -> RollbackCreatedOut:
    record, job = await service.request_rollback(db, user, task_id, application_id, settings=settings, ip=client.ip,
                                                 wake=_wake(request))
    return RollbackCreatedOut(rollback=RollbackOut.model_validate(record), job=ExecutionJobOut.model_validate(job))


@router.post(T + "/executions", response_model=ExecutionJobOut, status_code=status.HTTP_202_ACCEPTED)
async def request_execution(task_id: uuid.UUID, body: ExecutionRequest, request: Request, response: Response,
                            user: CurrentUser, db: DB, client: Client, settings: AppSettings) -> ExecutionJobOut:
    job, created = await service.request_execution(db, user, task_id, command_key=body.command,
                                                   client_request_id=body.client_request_id,
                                                   provider=request.app.state.sandbox_provider, settings=settings,
                                                   ip=client.ip, wake=_wake(request))
    if not created:
        response.status_code = status.HTTP_200_OK
    return ExecutionJobOut.model_validate(job)


@router.get(T + "/executions", response_model=list[ExecutionJobOut])
async def list_jobs(task_id: uuid.UUID, user: CurrentUser, db: DB, before: Annotated[uuid.UUID | None, Query()] = None,
                    limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[ExecutionJobOut]:
    return [ExecutionJobOut.model_validate(j) for j in await service.list_jobs(db, user, task_id, before=before, limit=limit)]


@router.get(T + "/executions/{job_id}", response_model=ExecutionJobOut)
async def job_detail(task_id: uuid.UUID, job_id: uuid.UUID, user: CurrentUser, db: DB) -> ExecutionJobOut:
    return ExecutionJobOut.model_validate(await service.job_detail(db, user, task_id, job_id))


@router.get(T + "/executions/{job_id}/logs", response_model=LogPageOut)
async def job_logs(task_id: uuid.UUID, job_id: uuid.UUID, user: CurrentUser, db: DB,
                   after: Annotated[int | None, Query(ge=0)] = None,
                   limit: Annotated[int, Query(ge=1, le=500)] = 200) -> LogPageOut:
    rows = await service.job_logs(db, user, task_id, job_id, after=after, limit=limit + 1)
    page = rows[:limit]
    return LogPageOut(logs=[LogOut.model_validate(r) for r in page], next_after=page[-1].seq if len(rows) > limit else None)


@router.post(T + "/executions/{job_id}/cancel", response_model=ExecutionJobOut)
async def cancel_job(task_id: uuid.UUID, job_id: uuid.UUID, user: CurrentUser, db: DB, client: Client) -> ExecutionJobOut:
    return ExecutionJobOut.model_validate(await service.cancel_job(db, user, task_id, job_id, ip=client.ip))


@router.post(T + "/executions/{job_id}/retry", response_model=ExecutionJobOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_job(task_id: uuid.UUID, job_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                    settings: AppSettings) -> ExecutionJobOut:
    job = await service.retry_job(db, user, task_id, job_id, provider=request.app.state.sandbox_provider,
                                  settings=settings, ip=client.ip, wake=_wake(request))
    return ExecutionJobOut.model_validate(job)
