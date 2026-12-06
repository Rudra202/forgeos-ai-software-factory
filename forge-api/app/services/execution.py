"""Execution and patch application use cases: authorization, verification, limits and audit.

Roles (per workspace; non-members always get 404):
* viewer: read capabilities, policy, working copy, applications, executions and logs;
* editor/owner: create/discard working copies, request applications, rollbacks, executions; cancel and retry;
* owner: change the project's execution policy.

Approval never applies anything. Applying is a separate request that must name the exact patch version and
fingerprint the person saw; ForgeOS re-verifies the approval, the fingerprint, freshness and the base before
queueing, and the worker verifies everything again before writing the working copy. Code execution is only
possible with a validated sandbox provider; otherwise requests are refused with the BLOCKED reason.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from forge_control.execution.sandbox import ExecutionPolicy, PolicyError, SandboxProvider
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import Conflict, NotFound, TooManyRequests
from app.models import (
    AppliedFile,
    ExecutionJob,
    ExecutionLog,
    ExecutionPolicyRow,
    PatchApplication,
    PatchFile,
    PatchValidationResult,
    RepositorySnapshot,
    RollbackRecord,
    SnapshotFile,
    User,
    WorkingCopy,
    WorkingCopyFile,
)
from app.models.execution import ACTIVE_EXECUTION
from app.security import attempt_limits
from app.services import audit
from app.services import engineering as eng
from app.services import engineering_state as state
from app.services.engineering import TaskAccess, Unprocessable, task_access
from app.services.tenancy import project_access

REQUEST_ACTIONS = ("execution.apply_request", "execution.rollback_request", "execution.run_request", "execution.retry")
MAX_FILE_VIEW = 512 * 1024


def default_policy() -> ExecutionPolicy:
    return ExecutionPolicy()


# --- policy -------------------------------------------------------------------------------------------------------

async def effective_policy(db: AsyncSession, project_id: uuid.UUID) -> tuple[ExecutionPolicy, int]:
    row = (await db.execute(select(ExecutionPolicyRow).where(ExecutionPolicyRow.project_id == project_id))).scalars().first()
    if row is None:
        return default_policy(), 0
    return ExecutionPolicy.from_dict(row.policy), row.version


async def get_policy(db: AsyncSession, user: User, project_id: uuid.UUID) -> tuple[ExecutionPolicy, int]:
    await project_access(db, user, project_id)
    return await effective_policy(db, project_id)


async def put_policy(db: AsyncSession, user: User, project_id: uuid.UUID, *, data: dict[str, Any], expected_version: int,
                     ip: str | None) -> tuple[ExecutionPolicy, int]:
    access = await project_access(db, user, project_id, "owner")
    try:
        policy = ExecutionPolicy.from_dict(data)
    except PolicyError as exc:
        raise Unprocessable(str(exc)) from None
    row = (await db.execute(select(ExecutionPolicyRow).where(ExecutionPolicyRow.project_id == project_id)
                            .with_for_update())).scalars().first()
    current = row.version if row else 0
    if current != expected_version:
        raise Conflict(f"The policy changed since you loaded it (version {current}); reload and try again")
    if row is None:
        row = ExecutionPolicyRow(project_id=project_id, policy=policy.to_dict(), version=1, updated_by=user.id)
        db.add(row)
    else:
        row.policy, row.version, row.updated_by = policy.to_dict(), row.version + 1, user.id
    await db.flush()
    audit.record(db, "execution.policy_update", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id,
                 details={"version": row.version, "commands": list(policy.commands), "timeout_s": policy.limits.timeout_s})
    await db.commit()
    return policy, row.version


# --- helpers ---------------------------------------------------------------------------------------------------------

async def _rate_limit(db: AsyncSession, user: User, settings: Settings) -> None:
    wait = await attempt_limits.retry_after(db, actions=REQUEST_ACTIONS, limit=settings.execution_max_requests_per_hour,
                                            window_seconds=3600, actor_id=user.id)
    if wait is not None:
        raise TooManyRequests("Too many execution requests. Try again later.", retry_after=wait)


async def _capacity(db: AsyncSession, access: TaskAccess, settings: Settings) -> None:
    active = (ExecutionJob.status.in_(ACTIVE_EXECUTION))
    per_project = (await db.execute(select(func.count()).where(ExecutionJob.project_id == access.project.id, active))).scalar_one()
    if per_project >= settings.execution_max_active_per_project:
        raise TooManyRequests("This project already has the maximum number of queued or running execution jobs",
                              retry_after=30)
    per_ws = (await db.execute(select(func.count()).where(ExecutionJob.workspace_id == access.project.workspace_id,
                                                          active))).scalar_one()
    if per_ws >= settings.execution_max_active_per_workspace:
        raise TooManyRequests("This workspace already has the maximum number of queued or running execution jobs",
                              retry_after=30)


async def _active_copy(db: AsyncSession, task_id: uuid.UUID, *, lock: bool = False) -> WorkingCopy | None:
    stmt = select(WorkingCopy).where(WorkingCopy.task_id == task_id, WorkingCopy.status == "active")
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalars().first()


async def _active_job(db: AsyncSession, copy_id: uuid.UUID) -> ExecutionJob | None:
    return (await db.execute(select(ExecutionJob).where(ExecutionJob.working_copy_id == copy_id,
                                                        ExecutionJob.status.in_(ACTIVE_EXECUTION)))).scalars().first()


def _editable(access: TaskAccess) -> None:
    if access.project.status != "active":
        raise Conflict("Archived projects cannot change working copies or run jobs")
    if access.task.status == "cancelled":
        raise Conflict("This task is cancelled")


def _job(access: TaskAccess, copy: WorkingCopy, user: User, *, kind: str, policy: ExecutionPolicy, command_key: str | None = None,
         application_id: uuid.UUID | None = None, rollback_id: uuid.UUID | None = None,
         client_request_id: uuid.UUID | None = None) -> ExecutionJob:
    return ExecutionJob(task_id=access.task.id, project_id=access.project.id, workspace_id=access.project.workspace_id,
                        working_copy_id=copy.id, kind=kind, status="queued", policy=policy.to_dict(), command_key=command_key,
                        timeout_s=policy.limits.timeout_s if kind == "test" else 120, application_id=application_id,
                        rollback_id=rollback_id, client_request_id=client_request_id, requested_by=user.id)


# --- working copies ---------------------------------------------------------------------------------------------------

async def working_copy_detail(db: AsyncSession, user: User, task_id: uuid.UUID) -> dict[str, Any]:
    access = await task_access(db, user, task_id, share=True)
    copy = await _active_copy(db, task_id)
    files: list[Any] = []
    job = None
    if copy is not None:
        files = list((await db.execute(select(WorkingCopyFile.path, WorkingCopyFile.sha256, func.length(WorkingCopyFile.content),
                                              WorkingCopyFile.application_id)
                                       .where(WorkingCopyFile.working_copy_id == copy.id).order_by(WorkingCopyFile.path)
                                       .limit(500))).all())
        job = await _active_job(db, copy.id)
    await db.commit()
    return {"access": access, "copy": copy, "files": files, "active_job": job}


async def create_working_copy(db: AsyncSession, user: User, task_id: uuid.UUID, *, ip: str | None) -> tuple[WorkingCopy, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    existing = await _active_copy(db, task_id)
    if existing is not None:
        await db.commit()
        return existing, False
    task = access.task
    snapshot_id = commit = None
    if task.current_patch_version is not None:
        patch = await eng._patch_row(db, task.id, task.current_patch_version)
        snapshot_id, commit = patch.snapshot_id, patch.base_commit_sha
    elif task.current_plan_version is not None:
        plan = await eng._plan_row(db, task.id, task.current_plan_version)
        snapshot_id, commit = plan.snapshot_id, plan.commit_sha
    if snapshot_id is None:
        raise Conflict("Generate a plan first: a working copy starts from the plan's repository snapshot")
    snap = await db.get(RepositorySnapshot, snapshot_id)
    if snap is None or snap.status != "completed" or snap.commit_sha != commit:
        raise Conflict("The repository snapshot of this task is no longer available")
    copy = WorkingCopy(task_id=task.id, project_id=access.project.id, snapshot_id=snapshot_id, commit_sha=commit,
                       created_by=user.id)
    db.add(copy)
    await db.flush()
    db.add(state.event(task.id, "working_copy_created", user.id, commit=commit[:12]))
    audit.record(db, "execution.working_copy_create", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="working_copy", target_id=copy.id, details={"task_id": str(task.id), "commit": commit})
    await db.commit()
    await db.refresh(copy)
    return copy, True


async def discard_working_copy(db: AsyncSession, user: User, task_id: uuid.UUID, *, ip: str | None) -> None:
    access = await task_access(db, user, task_id, "editor", lock=True)
    copy = await _active_copy(db, task_id, lock=True)
    if copy is None:
        raise NotFound("No active working copy")
    if await _active_job(db, copy.id):
        raise Conflict("A job is running on this working copy")
    removed = (await db.execute(WorkingCopyFile.__table__.delete().where(WorkingCopyFile.working_copy_id == copy.id))).rowcount
    copy.status, copy.discarded_at, copy.version = "discarded", func.now(), copy.version + 1
    db.add(state.event(task_id, "working_copy_discarded", user.id, files=removed))
    audit.record(db, "execution.working_copy_discard", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="working_copy", target_id=copy.id, details={"files": removed})
    await db.commit()


async def working_copy_file(db: AsyncSession, user: User, task_id: uuid.UUID, path: str) -> dict[str, Any]:
    await task_access(db, user, task_id)
    copy = await _active_copy(db, task_id)
    if copy is None:
        raise NotFound("No active working copy")
    row = (await db.execute(select(WorkingCopyFile).where(WorkingCopyFile.working_copy_id == copy.id,
                                                          WorkingCopyFile.path == path))).scalars().first()
    if row is not None:
        if row.content is None:
            return {"path": path, "source": "working_copy", "deleted": True, "content": None, "sha256": None}
        return {"path": path, "source": "working_copy", "deleted": False, "content": row.content[:MAX_FILE_VIEW],
                "sha256": row.sha256}
    snap_file = (await db.execute(select(SnapshotFile).where(SnapshotFile.snapshot_id == copy.snapshot_id,
                                                             SnapshotFile.path == path))).scalars().first()
    if snap_file is None or snap_file.content is None:
        raise NotFound("File not found in the working copy")
    return {"path": path, "source": "snapshot", "deleted": False, "content": snap_file.content[:MAX_FILE_VIEW],
            "sha256": snap_file.sha256}


# --- applications ----------------------------------------------------------------------------------------------------

async def request_application(db: AsyncSession, user: User, task_id: uuid.UUID, *, patch_version: int, patch_digest: str,
                              client_request_id: uuid.UUID | None, settings: Settings, ip: str | None,
                              wake: Callable[[], None]) -> tuple[PatchApplication, ExecutionJob, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    task = access.task
    if client_request_id is not None:
        same = (await db.execute(select(PatchApplication).where(PatchApplication.task_id == task.id,
                                                                PatchApplication.client_request_id == client_request_id))).scalars().first()
        if same is not None:
            job = (await db.execute(select(ExecutionJob).where(ExecutionJob.application_id == same.id)
                                    .order_by(ExecutionJob.created_at.desc()).limit(1))).scalars().first()
            await db.commit()
            return same, job, False
    if task.status != "approved":
        raise Conflict(f"Only approved proposals can be applied (status: {task.status}); approval and application are "
                       "separate steps")
    if task.current_patch_version != patch_version:
        raise Conflict("That patch version is not the current, approved version")
    decision = (await db.execute(state.current_decision_stmt(task))).scalars().first()
    if decision is None or decision.decision != "approved":
        raise Conflict("There is no valid approval for the current plan and patch versions")
    patch = await eng._patch_row(db, task.id, patch_version)
    if not (decision.patch_digest == patch.digest == patch_digest):
        raise Conflict("The fingerprint does not match the approved patch; review the current version")
    files = list((await db.execute(select(PatchFile).where(PatchFile.patch_id == patch.id))).scalars())
    fresh = await eng.patch_freshness(db, access.project.id, patch, files)
    if fresh["status"] == "stale":
        raise Conflict(f"The patch is stale: {fresh['reason']}")
    checks = {r.kind: r.status for r in (await db.execute(select(PatchValidationResult).where(
        PatchValidationResult.patch_id == patch.id))).scalars()}
    if checks.get("patch_integrity") != "passed" or checks.get("path_policy") != "passed":
        raise Conflict("The patch did not pass integrity and path validation")
    copy = await _active_copy(db, task.id, lock=True)
    if copy is None:
        if patch.snapshot_id is None:
            raise Conflict("The snapshot of this patch no longer exists")
        copy = WorkingCopy(task_id=task.id, project_id=access.project.id, snapshot_id=patch.snapshot_id,
                           commit_sha=patch.base_commit_sha, created_by=user.id)
        db.add(copy)
        await db.flush()
        db.add(state.event(task.id, "working_copy_created", user.id, commit=patch.base_commit_sha[:12]))
    if copy.snapshot_id != patch.snapshot_id or copy.commit_sha != patch.base_commit_sha:
        raise Conflict("The working copy is based on a different snapshot or commit than this patch; discard it first")
    active = await _active_job(db, copy.id)
    if active is not None:
        raise Conflict(f"A {active.kind} job is already queued or running on this working copy")
    applied = (await db.execute(select(PatchApplication.id).where(PatchApplication.working_copy_id == copy.id,
                                                                  PatchApplication.status == "applied"))).first()
    if applied is not None:
        raise Conflict("A patch is already applied to this working copy; roll it back first")
    await _capacity(db, access, settings)
    await _rate_limit(db, user, settings)
    policy, _v = await effective_policy(db, access.project.id)
    application = PatchApplication(task_id=task.id, working_copy_id=copy.id, patch_id=patch.id, approval_id=decision.id,
                                   plan_version=decision.plan_version, patch_version=patch_version, patch_digest=patch.digest,
                                   client_request_id=client_request_id, requested_by=user.id)
    db.add(application)
    await db.flush()
    job = _job(access, copy, user, kind="apply", policy=policy, application_id=application.id)
    db.add(job)
    await db.flush()
    db.add(state.event(task.id, "application_requested", user.id, patch_version=patch_version, job_id=str(job.id)))
    audit.record(db, "execution.apply_request", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id,
                 details={"patch_version": patch_version, "digest": patch.digest, "job_id": str(job.id)})
    await db.commit()
    await db.refresh(application)
    await db.refresh(job)
    wake()
    return application, job, True


async def list_applications(db: AsyncSession, user: User, task_id: uuid.UUID, *, limit: int) -> list[PatchApplication]:
    await task_access(db, user, task_id)
    rows = await db.execute(select(PatchApplication).where(PatchApplication.task_id == task_id)
                            .order_by(PatchApplication.created_at.desc()).limit(limit))
    return list(rows.scalars())


async def application_detail(db: AsyncSession, user: User, task_id: uuid.UUID, application_id: uuid.UUID) -> dict[str, Any]:
    await task_access(db, user, task_id)
    app_row = (await db.execute(select(PatchApplication).where(PatchApplication.id == application_id,
                                                               PatchApplication.task_id == task_id))).scalars().first()
    if app_row is None:
        raise NotFound("Application not found")
    files = list((await db.execute(select(AppliedFile).where(AppliedFile.application_id == app_row.id)
                                   .order_by(AppliedFile.path))).scalars())
    rollbacks = list((await db.execute(select(RollbackRecord).where(RollbackRecord.application_id == app_row.id)
                                       .order_by(RollbackRecord.created_at.desc()).limit(20))).scalars())
    return {"application": app_row, "files": files, "rollbacks": rollbacks}


async def request_rollback(db: AsyncSession, user: User, task_id: uuid.UUID, application_id: uuid.UUID, *,
                           settings: Settings, ip: str | None, wake: Callable[[], None]) -> tuple[RollbackRecord, ExecutionJob]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    app_row = (await db.execute(select(PatchApplication).where(PatchApplication.id == application_id,
                                                               PatchApplication.task_id == task_id)
                                .with_for_update())).scalars().first()
    if app_row is None:
        raise NotFound("Application not found")
    if app_row.status != "applied":
        raise Conflict(f"Only applied patches can be rolled back (status: {app_row.status})")
    copy = await _active_copy(db, task_id, lock=True)
    if copy is None or copy.id != app_row.working_copy_id:
        raise Conflict("The working copy of this application is no longer active")
    if await _active_job(db, copy.id):
        raise Conflict("A job is already queued or running on this working copy")
    await _capacity(db, access, settings)
    await _rate_limit(db, user, settings)
    policy, _v = await effective_policy(db, access.project.id)
    record = RollbackRecord(application_id=app_row.id, requested_by=user.id)
    db.add(record)
    await db.flush()
    job = _job(access, copy, user, kind="rollback", policy=policy, application_id=app_row.id, rollback_id=record.id)
    db.add(job)
    await db.flush()
    db.add(state.event(task_id, "rollback_requested", user.id, patch_version=app_row.patch_version, job_id=str(job.id)))
    audit.record(db, "execution.rollback_request", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task_id, details={"application_id": str(app_row.id)})
    await db.commit()
    await db.refresh(record)
    await db.refresh(job)
    wake()
    return record, job


# --- executions --------------------------------------------------------------------------------------------------------

async def request_execution(db: AsyncSession, user: User, task_id: uuid.UUID, *, command_key: str,
                            client_request_id: uuid.UUID | None, provider: SandboxProvider, settings: Settings,
                            ip: str | None, wake: Callable[[], None]) -> tuple[ExecutionJob, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    if client_request_id is not None:
        same = (await db.execute(select(ExecutionJob).where(ExecutionJob.task_id == task_id,
                                                            ExecutionJob.client_request_id == client_request_id))).scalars().first()
        if same is not None:
            await db.commit()
            return same, False
    policy, _v = await effective_policy(db, access.project.id)
    try:
        policy.command(command_key)
    except PolicyError as exc:
        raise Unprocessable(str(exc)) from None
    copy = await _active_copy(db, task_id, lock=True)
    if copy is None:
        raise Conflict("Create a working copy (or apply an approved patch) first")
    caps = provider.capabilities()
    if not caps.can_execute:
        db.add(state.event(task_id, "execution_blocked", user.id, command=command_key, provider=caps.provider))
        audit.record(db, "execution.blocked", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                     target_type="engineering_task", target_id=task_id, details={"command": command_key, "provider": caps.provider})
        await db.commit()
        raise Conflict(f"Execution is BLOCKED: {caps.reason}")
    if await _active_job(db, copy.id):
        raise Conflict("A job is already queued or running on this working copy")
    await _capacity(db, access, settings)
    await _rate_limit(db, user, settings)
    job = _job(access, copy, user, kind="test", policy=policy, command_key=command_key, client_request_id=client_request_id)
    db.add(job)
    await db.flush()
    db.add(state.event(task_id, "execution_requested", user.id, command=command_key, job_id=str(job.id)))
    audit.record(db, "execution.run_request", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task_id, details={"command": command_key, "job_id": str(job.id)})
    await db.commit()
    await db.refresh(job)
    wake()
    return job, True


async def list_jobs(db: AsyncSession, user: User, task_id: uuid.UUID, *, before: uuid.UUID | None,
                    limit: int) -> list[ExecutionJob]:
    await task_access(db, user, task_id)
    stmt = select(ExecutionJob).where(ExecutionJob.task_id == task_id)
    if before is not None:
        cursor = (await db.execute(select(ExecutionJob.created_at, ExecutionJob.id).where(
            ExecutionJob.id == before, ExecutionJob.task_id == task_id))).first()
        if cursor is None:
            raise NotFound("Job not found")
        stmt = stmt.where((ExecutionJob.created_at < cursor.created_at)
                          | ((ExecutionJob.created_at == cursor.created_at) & (ExecutionJob.id < cursor.id)))
    rows = await db.execute(stmt.order_by(ExecutionJob.created_at.desc(), ExecutionJob.id.desc()).limit(limit))
    return list(rows.scalars())


async def _job_row(db: AsyncSession, task_id: uuid.UUID, job_id: uuid.UUID, *, lock: bool = False) -> ExecutionJob:
    stmt = select(ExecutionJob).where(ExecutionJob.id == job_id, ExecutionJob.task_id == task_id)
    if lock:
        stmt = stmt.with_for_update()
    job = (await db.execute(stmt)).scalars().first()
    if job is None:
        raise NotFound("Job not found")
    return job


async def job_detail(db: AsyncSession, user: User, task_id: uuid.UUID, job_id: uuid.UUID) -> ExecutionJob:
    await task_access(db, user, task_id)
    return await _job_row(db, task_id, job_id)


async def job_logs(db: AsyncSession, user: User, task_id: uuid.UUID, job_id: uuid.UUID, *, after: int | None,
                   limit: int) -> list[ExecutionLog]:
    await task_access(db, user, task_id)
    job = await _job_row(db, task_id, job_id)
    stmt = select(ExecutionLog).where(ExecutionLog.job_id == job.id)
    if after is not None:
        stmt = stmt.where(ExecutionLog.seq > after)
    return list((await db.execute(stmt.order_by(ExecutionLog.seq).limit(limit))).scalars())


async def cancel_job(db: AsyncSession, user: User, task_id: uuid.UUID, job_id: uuid.UUID, *, ip: str | None) -> ExecutionJob:
    access = await task_access(db, user, task_id, "editor", lock=True)
    job = await _job_row(db, task_id, job_id, lock=True)
    if job.status not in ACTIVE_EXECUTION:
        raise Conflict(f"Only queued or running jobs can be cancelled (status: {job.status})")
    if job.status == "queued":
        job.status, job.finished_at, job.error = "cancelled", func.now(), "Cancelled before it started"
        await _settle_cancelled(db, job)
    else:
        job.cancel_requested = True  # the worker stops at its next safe point; nothing partial is written
    db.add(state.event(task_id, "execution_cancel_requested", user.id, job_id=str(job.id), job_kind=job.kind))
    audit.record(db, "execution.cancel", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="execution_job", target_id=job.id)
    await db.commit()
    await db.refresh(job)
    return job


async def _settle_cancelled(db: AsyncSession, job: ExecutionJob) -> None:
    if job.kind == "apply" and job.application_id:
        app_row = await db.get(PatchApplication, job.application_id)
        if app_row is not None and app_row.status == "queued":
            app_row.status = "cancelled"
    if job.kind == "rollback" and job.rollback_id:
        record = await db.get(RollbackRecord, job.rollback_id)
        if record is not None and record.status == "queued":
            record.status, record.finished_at = "cancelled", func.now()


async def retry_job(db: AsyncSession, user: User, task_id: uuid.UUID, job_id: uuid.UUID, *, provider: SandboxProvider,
                    settings: Settings, ip: str | None, wake: Callable[[], None]) -> ExecutionJob:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    job = await _job_row(db, task_id, job_id, lock=True)
    if job.status not in ("failed", "interrupted", "timed_out"):
        raise Conflict(f"Only failed, interrupted or timed-out jobs can be retried (status: {job.status})")
    if job.kind == "test" and not provider.capabilities().can_execute:
        raise Conflict(f"Execution is BLOCKED: {provider.capabilities().reason}")
    if job.kind == "apply":
        app_row = await db.get(PatchApplication, job.application_id) if job.application_id else None
        if app_row is None or app_row.status not in ("queued", "failed"):
            raise Conflict("This application can't be retried; request a new application")
        app_row.status, app_row.error, app_row.problems = "queued", None, []
    if job.kind == "rollback":
        record = await db.get(RollbackRecord, job.rollback_id) if job.rollback_id else None
        if record is None or record.status not in ("queued", "failed"):
            raise Conflict("This rollback can't be retried; request a new rollback")
        record.status, record.reason = "queued", None
    copy = await db.get(WorkingCopy, job.working_copy_id)
    if copy is None or copy.status != "active":
        raise Conflict("The working copy is no longer active")
    if await _active_job(db, copy.id):
        raise Conflict("Another job is queued or running on this working copy")
    await _capacity(db, access, settings)
    await _rate_limit(db, user, settings)
    job.status, job.error, job.summary, job.cancel_requested = "queued", None, None, False
    job.started_at = job.finished_at = None
    db.add(state.event(task_id, "execution_retried", user.id, job_id=str(job.id), job_kind=job.kind))
    audit.record(db, "execution.retry", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="execution_job", target_id=job.id)
    await db.commit()
    await db.refresh(job)
    wake()
    return job

