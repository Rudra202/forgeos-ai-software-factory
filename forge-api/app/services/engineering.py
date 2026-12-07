"""Engineering task use cases: authorization, concurrency, rate limits, approvals and audit.

Roles (per workspace; non-members always get 404, so nothing about another workspace's tasks is revealed):
* viewer: read tasks, plans, patches, diffs, review findings, validation and history;
* editor/owner: create and edit tasks, request plans/patches/reviews, revise patches, approve, reject, cancel.

Every mutation locks the task row and checks the caller's expected version where it matters, so concurrent edits
fail with 409 instead of overwriting each other. Approval binds (plan version, patch version, patch digest); any
later change invalidates it. Nothing here applies a patch anywhere.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from forge_control.engineering import PatchPathError, ProposalStore, ProposalWorkspace
from forge_control.intelligence import BoundedSnapshotAccess
from forge_control.repository import InvalidRepoPath, normalize_repo_path
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import Conflict, DomainError, Forbidden, NotFound, TooManyRequests
from app.models import (
    ROLE_RANK,
    ApprovalRecord,
    EngineeringJob,
    EngineeringTask,
    EngineeringTaskEvent,
    ImplementationStep,
    PatchFile,
    PatchReviewFinding,
    PatchValidationResult,
    Project,
    ProjectRepository,
    ProposedPatch,
    RepositorySnapshot,
    TaskPlanVersion,
    TaskRequirement,
    User,
    WorkspaceMember,
)
from app.security import attempt_limits
from app.services import audit
from app.services import engineering_state as state
from app.services.intelligence import limits as access_limits
from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady
from app.services.tenancy import project_access

TASK_NOT_FOUND = "Engineering task not found"
TASK_ACTION = "engineering.task_create"
REQUEST_ACTIONS = ("engineering.plan_request", "engineering.patch_request", "engineering.review_request",
                   "engineering.patch_revise", "engineering.job_retry")
DIFF_PREVIEW_CHARS = 100_000
DIFF_MAX_CHARS = 1_000_000


class Unprocessable(DomainError):
    status_code = 422


@dataclass(frozen=True)
class TaskAccess:
    task: EngineeringTask
    project: Project
    role: str


async def task_access(db: AsyncSession, user: User, task_id: uuid.UUID, minimum: str = "viewer", *,
                      lock: bool = False, share: bool = False) -> TaskAccess:
    stmt = (select(EngineeringTask, Project, WorkspaceMember.role)
            .join(Project, Project.id == EngineeringTask.project_id)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
            .where(EngineeringTask.id == task_id, WorkspaceMember.user_id == user.id))
    if lock:
        stmt = stmt.with_for_update(of=EngineeringTask).execution_options(populate_existing=True)
    elif share:
        # Consistent multi-row read (task + its jobs/decisions): waits for a worker's in-flight commit, or holds the
        # worker off until this read ends, so READ COMMITTED can't mix an old task row with a newer job row.
        stmt = stmt.with_for_update(of=EngineeringTask, read=True).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise NotFound(TASK_NOT_FOUND)
    access = TaskAccess(*row)
    if ROLE_RANK[access.role] < ROLE_RANK[minimum]:
        raise Forbidden(f"This action requires the {minimum} role")
    return access


async def _rate_limit(db: AsyncSession, user: User, actions: tuple[str, ...], limit: int, what: str) -> None:
    wait = await attempt_limits.retry_after(db, actions=actions, limit=limit, window_seconds=3600, actor_id=user.id)
    if wait is not None:
        raise TooManyRequests(f"Too many {what}. Try again later.", retry_after=wait)


async def refresh_status(db: AsyncSession, task: EngineeringTask) -> None:
    active = (await db.execute(state.active_job_stmt(task.id))).scalars().first()
    decision = None
    if task.current_patch_version is not None:
        record = (await db.execute(state.current_decision_stmt(task))).scalars().first()
        decision = record.decision if record else None
    task.status = state.derive_status(task, active.kind if active else None, decision)


async def _invalidate(db: AsyncSession, task: EngineeringTask, reason: str, actor: uuid.UUID | None) -> None:
    rows = (await db.execute(state.invalidate_stmt(task.id, reason))).all()
    if any(d == "approved" for _i, d in rows):
        db.add(state.event(task.id, "approval_invalidated", actor, reason=reason))


def _editable(access: TaskAccess) -> None:
    if access.project.status != "active":
        raise Conflict("Archived projects cannot change engineering tasks")
    if access.task.status == "cancelled":
        raise Conflict("This task is cancelled")


async def _active_job(db: AsyncSession, task_id: uuid.UUID) -> EngineeringJob | None:
    return (await db.execute(state.active_job_stmt(task_id))).scalars().first()


async def _check_workspace_capacity(db: AsyncSession, workspace_id: uuid.UUID, settings: Settings) -> None:
    """Bounded queue: refuse new work when a workspace already has too many queued or running jobs."""
    active = (await db.execute(
        select(func.count(EngineeringJob.id)).join(EngineeringTask, EngineeringTask.id == EngineeringJob.task_id)
        .join(Project, Project.id == EngineeringTask.project_id)
        .where(Project.workspace_id == workspace_id, EngineeringJob.status.in_(("queued", "running"))))).scalar_one()
    if active >= settings.engineering_max_active_jobs_per_workspace:
        raise TooManyRequests(f"This workspace already has {active} engineering jobs queued or running. "
                              "Wait for some to finish and try again.", retry_after=30)


# --- tasks -----------------------------------------------------------------------------------------------------

async def create_task(db: AsyncSession, user: User, project_id: uuid.UUID, *, title: str, description: str,
                      client_request_id: uuid.UUID | None, settings: Settings, ip: str | None) -> tuple[EngineeringTask, bool]:
    access = await project_access(db, user, project_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot start engineering tasks")
    if client_request_id is not None:
        existing = (await db.execute(select(EngineeringTask).where(
            EngineeringTask.project_id == project_id, EngineeringTask.client_request_id == client_request_id))).scalars().first()
        if existing is not None:
            return existing, False
    await _rate_limit(db, user, (TASK_ACTION,), settings.engineering_max_tasks_per_hour, "new engineering tasks")
    task = EngineeringTask(project_id=project_id, title=title, description=description, status="draft",
                           client_request_id=client_request_id, created_by=user.id)
    db.add(task)
    await db.flush()
    db.add(state.event(task.id, "task_created", user.id))
    audit.record(db, TASK_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id, details={"project_id": str(project_id)})
    await db.commit()
    await db.refresh(task)
    return task, True


async def list_tasks(db: AsyncSession, user: User, project_id: uuid.UUID, *, before: uuid.UUID | None,
                     limit: int) -> list[EngineeringTask]:
    await project_access(db, user, project_id)
    stmt = select(EngineeringTask).where(EngineeringTask.project_id == project_id)
    if before is not None:
        cursor = (await db.execute(select(EngineeringTask.created_at, EngineeringTask.id).where(
            EngineeringTask.id == before, EngineeringTask.project_id == project_id))).first()
        if cursor is None:
            raise NotFound(TASK_NOT_FOUND)
        stmt = stmt.where((EngineeringTask.created_at < cursor.created_at)
                          | ((EngineeringTask.created_at == cursor.created_at) & (EngineeringTask.id < cursor.id)))
    rows = await db.execute(stmt.order_by(EngineeringTask.created_at.desc(), EngineeringTask.id.desc()).limit(limit))
    return list(rows.scalars())


async def task_detail(db: AsyncSession, user: User, task_id: uuid.UUID) -> dict[str, Any]:
    access = await task_access(db, user, task_id, share=True)
    task = access.task
    active = await _active_job(db, task.id)
    latest_job = active or (await db.execute(select(EngineeringJob).where(EngineeringJob.task_id == task.id)
                                             .order_by(EngineeringJob.created_at.desc()).limit(1))).scalars().first()
    decision = None
    if task.current_patch_version is not None:
        decision = (await db.execute(state.current_decision_stmt(task))).scalars().first()
    snapshot = await _latest_completed_snapshot(db, access.project.id)
    await db.commit()  # release the share lock now (objects stay loaded: expire_on_commit=False)
    return {"task": task, "role": access.role, "project_status": access.project.status, "active_job": active,
            "latest_job": latest_job, "decision": decision, "snapshot_available": snapshot is not None}


async def update_task(db: AsyncSession, user: User, task_id: uuid.UUID, *, title: str | None, description: str | None,
                      expected_version: int, ip: str | None) -> EngineeringTask:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    task = access.task
    if task.version != expected_version:
        raise Conflict(f"The task changed since you loaded it (version {task.version}); reload and try again")
    if await _active_job(db, task.id):
        raise Conflict("A job is running for this task; wait for it to finish")
    changed = (title is not None and title != task.title) or (description is not None and description != task.description)
    if not changed:
        return task
    task.title = title if title is not None else task.title
    task.description = description if description is not None else task.description
    task.version += 1
    task.current_plan_version = None
    task.current_patch_version = None
    await _invalidate(db, task, "The task description changed", user.id)
    await refresh_status(db, task)
    db.add(state.event(task.id, "task_updated", user.id, version=task.version))
    audit.record(db, "engineering.task_update", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id, details={"version": task.version})
    await db.commit()
    await db.refresh(task)
    return task


# --- jobs --------------------------------------------------------------------------------------------------------

async def _latest_completed_snapshot(db: AsyncSession, project_id: uuid.UUID) -> RepositorySnapshot | None:
    return (await db.execute(
        select(RepositorySnapshot).join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
        .where(ProjectRepository.project_id == project_id, ProjectRepository.unlinked_at.is_(None),
               RepositorySnapshot.status == "completed")
        .order_by(RepositorySnapshot.created_at.desc()).limit(1))).scalars().first()


async def _queue(db: AsyncSession, user: User, access: TaskAccess, *, kind: str, workflow_key: str,
                 snapshot_id: uuid.UUID | None, plan_version: int | None, patch_version: int | None,
                 client_request_id: uuid.UUID | None, settings: Settings, ip: str | None,
                 wake: Callable[[], None], selection: dict[str, Any] | None = None) -> tuple[EngineeringJob, bool]:
    task = access.task
    if client_request_id is not None:
        same = (await db.execute(select(EngineeringJob).where(EngineeringJob.task_id == task.id,
                                                              EngineeringJob.client_request_id == client_request_id))).scalars().first()
        if same is not None:
            await db.commit()
            return same, False
    active = await _active_job(db, task.id)
    if active is not None:
        await db.commit()
        if active.kind == kind and active.plan_version == plan_version and active.patch_version == patch_version:
            return active, False  # duplicate request: the job is already queued or running
        raise Conflict(f"A {active.kind} job is already running for this task")
    await _rate_limit(db, user, REQUEST_ACTIONS, settings.engineering_max_requests_per_hour, "engineering requests")
    await _check_workspace_capacity(db, access.project.workspace_id, settings)
    job = EngineeringJob(task_id=task.id, kind=kind, workflow_key=workflow_key, status="queued", task_version=task.version,
                         snapshot_id=snapshot_id, plan_version=plan_version, patch_version=patch_version,
                         client_request_id=client_request_id, requested_by=user.id,
                         steps={"_selection": selection} if selection else {})
    db.add(job)
    await db.flush()
    await refresh_status(db, task)
    db.add(state.event(task.id, f"{kind}_requested", user.id, job_id=str(job.id), plan_version=plan_version,
                       patch_version=patch_version))
    audit.record(db, f"engineering.{kind}_request", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id,
                 details={"job_id": str(job.id), "kind": kind, **({"selection": selection} if selection else {})})
    await db.commit()
    await db.refresh(job)
    wake()
    return job, True


async def request_plan(db: AsyncSession, user: User, task_id: uuid.UUID, *, expected_version: int | None,
                       client_request_id: uuid.UUID | None, settings: Settings, ip: str | None,
                       wake: Callable[[], None], selection: dict[str, Any] | None = None) -> tuple[EngineeringJob, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    if expected_version is not None and access.task.version != expected_version:
        raise Conflict(f"The task changed since you loaded it (version {access.task.version}); reload and try again")
    snapshot = await _latest_completed_snapshot(db, access.project.id)
    if snapshot is None:
        raise Conflict("No completed repository snapshot: link a repository and ingest a snapshot first")
    return await _queue(db, user, access, kind="plan", workflow_key="engineering_plan", snapshot_id=snapshot.id,
                        plan_version=None, patch_version=None, client_request_id=client_request_id, settings=settings,
                        ip=ip, wake=wake, selection=selection)


async def request_patch(db: AsyncSession, user: User, task_id: uuid.UUID, *, plan_version: int,
                        client_request_id: uuid.UUID | None, settings: Settings, ip: str | None,
                        wake: Callable[[], None], selection: dict[str, Any] | None = None) -> tuple[EngineeringJob, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    if access.task.current_plan_version is None:
        raise Conflict("Generate a plan first")
    if access.task.current_plan_version != plan_version:
        raise Conflict(f"Plan version {plan_version} is not current (current: {access.task.current_plan_version})")
    plan = await _plan_row(db, access.task.id, plan_version)
    return await _queue(db, user, access, kind="patch", workflow_key="engineering_patch", snapshot_id=plan.snapshot_id,
                        plan_version=plan_version, patch_version=None, client_request_id=client_request_id,
                        settings=settings, ip=ip, wake=wake, selection=selection)


async def request_review(db: AsyncSession, user: User, task_id: uuid.UUID, version: int, *, settings: Settings,
                         ip: str | None, wake: Callable[[], None],
                         selection: dict[str, Any] | None = None) -> tuple[EngineeringJob, bool]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    if access.task.current_patch_version != version:
        raise Conflict("Only the current patch version can be reviewed")
    patch = await _patch_row(db, access.task.id, version)
    return await _queue(db, user, access, kind="review", workflow_key="engineering_review", snapshot_id=patch.snapshot_id,
                        plan_version=access.task.current_plan_version, patch_version=version, client_request_id=None,
                        settings=settings, ip=ip, wake=wake, selection=selection)


async def retry_job(db: AsyncSession, user: User, task_id: uuid.UUID, job_id: uuid.UUID, *, settings: Settings,
                    ip: str | None, wake: Callable[[], None],
                    selection: dict[str, Any] | None = None) -> EngineeringJob:
    """Re-queue the latest failed job. A job paused on a model failure (resumable ``_checkpoint`` taken at the
    task's current version) resumes from its failed step, optionally with another provider: completed steps are
    never re-run. Otherwise the checkpoint is dropped and the whole workflow runs again. ``selection`` replaces the
    job's provider choice; None means the server default (the UI sends nothing when "Server default" is picked)."""
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    job = (await db.execute(select(EngineeringJob).where(EngineeringJob.id == job_id, EngineeringJob.task_id == task_id)
                            .with_for_update())).scalars().first()
    if job is None:
        raise NotFound("Job not found")
    if job.status != "failed":
        raise Conflict(f"Only failed jobs can be retried (status: {job.status})")
    if await _active_job(db, task_id):
        raise Conflict("Another job is running for this task")
    latest = (await db.execute(select(EngineeringJob.id).where(EngineeringJob.task_id == task_id)
                               .order_by(EngineeringJob.created_at.desc()).limit(1))).scalar_one()
    if latest != job.id:
        raise Conflict("Only the most recent job can be retried")
    if job.attempts >= settings.engineering_max_job_attempts:
        raise Conflict(f"This job has failed {job.attempts} times (limit {settings.engineering_max_job_attempts}); "
                       "change the task or request a new plan instead of retrying")
    await _rate_limit(db, user, REQUEST_ACTIONS, settings.engineering_max_requests_per_hour, "engineering requests")
    await _check_workspace_capacity(db, access.project.workspace_id, settings)
    steps = dict(job.steps or {})
    if selection:
        steps["_selection"] = selection
    else:
        steps.pop("_selection", None)
    checkpoint = steps.get("_checkpoint")
    # A pause at the first step has nothing completed to keep: that retry is a plain re-run, and is reported as one.
    resume = (isinstance(checkpoint, dict) and checkpoint.get("resumable") is True
              and checkpoint.get("task_version") == access.task.version and bool(checkpoint.get("completed")))
    if not resume:
        steps.pop("_checkpoint", None)
    job.steps = steps
    job.status, job.error, job.progress, job.stage = "queued", None, 0, None
    job.task_version, job.started_at, job.finished_at = access.task.version, None, None
    await db.flush()
    await refresh_status(db, access.task)
    resumed_from = checkpoint.get("failed_step") if resume else None
    db.add(state.event(task_id, "job_retried", user.id, job_id=str(job.id), job_kind=job.kind, resumed_from=resumed_from,
                       provider=(selection or {}).get("provider")))
    audit.record(db, "engineering.job_retry", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task_id,
                 details={"job_id": str(job.id), "resumed_from": resumed_from, **({"selection": selection} if selection else {})})
    await db.commit()
    await db.refresh(job)
    wake()
    return job


# --- plans ---------------------------------------------------------------------------------------------------------

async def _plan_row(db: AsyncSession, task_id: uuid.UUID, version: int) -> TaskPlanVersion:
    row = (await db.execute(select(TaskPlanVersion).where(TaskPlanVersion.task_id == task_id,
                                                          TaskPlanVersion.version == version))).scalars().first()
    if row is None:
        raise NotFound("Plan version not found")
    return row


async def list_plans(db: AsyncSession, user: User, task_id: uuid.UUID, *, limit: int) -> tuple[TaskAccess, list[TaskPlanVersion]]:
    access = await task_access(db, user, task_id)
    rows = await db.execute(select(TaskPlanVersion).where(TaskPlanVersion.task_id == task_id)
                            .order_by(TaskPlanVersion.version.desc()).limit(limit))
    return access, list(rows.scalars())


async def plan_detail(db: AsyncSession, user: User, task_id: uuid.UUID, version: int) -> dict[str, Any]:
    access = await task_access(db, user, task_id)
    plan = await _plan_row(db, task_id, version)
    reqs = (await db.execute(select(TaskRequirement).where(TaskRequirement.plan_version_id == plan.id)
                             .order_by(TaskRequirement.position))).scalars().all()
    steps = (await db.execute(select(ImplementationStep).where(ImplementationStep.plan_version_id == plan.id)
                              .order_by(ImplementationStep.position))).scalars().all()
    return {"access": access, "plan": plan, "requirements": list(reqs), "steps": list(steps)}


# --- patches --------------------------------------------------------------------------------------------------------

async def _patch_row(db: AsyncSession, task_id: uuid.UUID, version: int) -> ProposedPatch:
    row = (await db.execute(select(ProposedPatch).where(ProposedPatch.task_id == task_id,
                                                        ProposedPatch.version == version))).scalars().first()
    if row is None:
        raise NotFound("Patch version not found")
    return row


async def list_patches(db: AsyncSession, user: User, task_id: uuid.UUID, *, limit: int) -> tuple[TaskAccess, list[Any]]:
    access = await task_access(db, user, task_id)
    rows = await db.execute(
        select(ProposedPatch, func.count(PatchFile.id), func.coalesce(func.sum(PatchFile.additions), 0),
               func.coalesce(func.sum(PatchFile.deletions), 0))
        .outerjoin(PatchFile, PatchFile.patch_id == ProposedPatch.id).where(ProposedPatch.task_id == task_id)
        .group_by(ProposedPatch.id).order_by(ProposedPatch.version.desc()).limit(limit))
    return access, [tuple(r) for r in rows.all()]


async def patch_freshness(db: AsyncSession, project_id: uuid.UUID, patch: ProposedPatch,
                          files: list[PatchFile]) -> dict[str, Any]:
    own_stmt, latest_stmt = state.freshness_inputs_stmts(patch.snapshot_id, project_id) if patch.snapshot_id else (None, None)
    own = (await db.execute(own_stmt)).scalar() if own_stmt is not None else None
    latest = (await db.execute(latest_stmt)).first() if latest_stmt is not None else None
    newer: dict[str, str] = {}
    if latest is not None and latest[1] is not None and latest[1] != patch.snapshot_id:
        newer = dict((await db.execute(state.newer_files_stmt(latest[1], [f.path for f in files]))).all())
    return state.freshness(patch.snapshot_id, own, latest, newer, [(f.path, f.change_type, f.base_sha256) for f in files])


async def patch_detail(db: AsyncSession, user: User, task_id: uuid.UUID, version: int) -> dict[str, Any]:
    access = await task_access(db, user, task_id)
    patch = await _patch_row(db, task_id, version)
    files = list((await db.execute(select(PatchFile).where(PatchFile.patch_id == patch.id)
                                   .order_by(PatchFile.position))).scalars())
    checks = list((await db.execute(select(PatchValidationResult).where(PatchValidationResult.patch_id == patch.id)
                                    .order_by(PatchValidationResult.position))).scalars())
    counts = dict((await db.execute(select(PatchReviewFinding.severity, func.count()).where(
        PatchReviewFinding.patch_id == patch.id).group_by(PatchReviewFinding.severity))).all())
    plan = (await db.execute(select(TaskPlanVersion.version).where(TaskPlanVersion.id == patch.plan_version_id))).scalar()
    return {"access": access, "patch": patch, "files": files, "validation": checks, "review_counts": counts,
            "plan_version": plan, "freshness": await patch_freshness(db, access.project.id, patch, files)}


async def patch_diff(db: AsyncSession, user: User, task_id: uuid.UUID, version: int, path: str) -> tuple[PatchFile, bool]:
    await task_access(db, user, task_id)
    patch = await _patch_row(db, task_id, version)
    row = (await db.execute(select(PatchFile).where(PatchFile.patch_id == patch.id, PatchFile.path == path))).scalars().first()
    if row is None:
        raise NotFound("File not in this patch")
    return row, len(row.diff) > DIFF_MAX_CHARS


async def review_findings(db: AsyncSession, user: User, task_id: uuid.UUID, version: int, *, after: int | None,
                          limit: int) -> tuple[TaskAccess, list[PatchReviewFinding]]:
    access = await task_access(db, user, task_id)
    patch = await _patch_row(db, task_id, version)
    stmt = select(PatchReviewFinding).where(PatchReviewFinding.patch_id == patch.id)
    if after is not None:
        stmt = stmt.where(PatchReviewFinding.position > after)
    rows = await db.execute(stmt.order_by(PatchReviewFinding.position).limit(limit))
    return access, list(rows.scalars())


def _build_revision(maker: sessionmaker[Session], snapshot_id: uuid.UUID, settings: Settings, base: list[dict[str, Any]],
                    overrides: list[dict[str, Any]], base_simulated: bool) -> ProposalWorkspace:
    access = BoundedSnapshotAccess(DbSnapshotReader(maker, snapshot_id), access_limits(settings))
    ws = ProposalWorkspace(generator="manual", simulated=False)
    store = ProposalStore(ws, access)
    keys = {f["path"]: f for f in base}
    edited = {o["path"] for o in overrides}
    carried = 0
    for f in base:
        if f["path"] in edited:
            continue
        if store.propose(f["path"], f["change_type"], f["new_content"], reason=f["reason"],
                         requirement_keys=f["requirement_keys"], unit_keys=f["unit_keys"]) is None:
            raise Conflict("The earlier version no longer applies to its snapshot; generate a new patch")
        carried += 1
    for o in overrides:
        if o["change_type"] == "revert":
            continue
        prev = keys.get(o["path"], {})
        before = len(ws.rejected)
        store.propose(o["path"], o["change_type"], o["content"], reason="Edited by a person",
                      requirement_keys=prev.get("requirement_keys", []), unit_keys=prev.get("unit_keys", []))
        if len(ws.rejected) > before:
            raise Unprocessable(f"{ws.rejected[-1]['path']}: {ws.rejected[-1]['reason']}")
    ws.simulated = base_simulated and carried > 0
    ws.summary = f"Revision by a person: {len(overrides)} file edit(s) on top of the previous version"
    return ws


async def revise_patch(db: AsyncSession, user: User, task_id: uuid.UUID, version: int, *, files: list[dict[str, Any]],
                       maker: sessionmaker[Session], settings: Settings, ip: str | None,
                       wake: Callable[[], None]) -> tuple[ProposedPatch, EngineeringJob]:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    task = access.task
    if task.current_patch_version != version:
        raise Conflict(f"Patch version {version} is not current (current: {task.current_patch_version}); reload first")
    if await _active_job(db, task.id):
        raise Conflict("A job is running for this task; wait for it to finish")
    await _rate_limit(db, user, REQUEST_ACTIONS, settings.engineering_max_requests_per_hour, "engineering requests")
    await _check_workspace_capacity(db, access.project.workspace_id, settings)
    overrides = []
    for f in files:
        try:
            path = normalize_repo_path(f["path"])
        except InvalidRepoPath as exc:
            raise Unprocessable(f"Unsafe path: {exc}") from None
        if any(o["path"] == path for o in overrides):
            raise Unprocessable(f"{path} appears twice")
        overrides.append({**f, "path": path})
    base_patch = await _patch_row(db, task.id, version)
    if base_patch.snapshot_id is None:
        raise Conflict("The snapshot of this patch no longer exists")
    base_rows = (await db.execute(select(PatchFile).where(PatchFile.patch_id == base_patch.id))).scalars().all()
    base = [{"path": r.path, "change_type": r.change_type, "new_content": r.new_content, "reason": r.reason,
             "requirement_keys": r.requirement_keys, "unit_keys": r.unit_keys} for r in base_rows]
    try:
        ws = await asyncio.to_thread(_build_revision, maker, base_patch.snapshot_id, settings, base, overrides,
                                     base_patch.simulated)
    except SnapshotNotReady:
        raise Conflict("The snapshot of this patch is no longer available") from None
    except PatchPathError as exc:
        raise Unprocessable(str(exc)) from None
    if not ws.files:
        raise Unprocessable("A revision must keep at least one file change")
    new_version = ((await db.execute(select(func.max(ProposedPatch.version)).where(ProposedPatch.task_id == task.id))).scalar() or 0) + 1
    patch, rows = state.patch_rows(ws, task_id=task.id, plan_version_id=base_patch.plan_version_id, version=new_version,
                                   snapshot_id=base_patch.snapshot_id, commit_sha=base_patch.base_commit_sha, user=user.id,
                                   parent_version=version)
    db.add(patch)
    await db.flush()
    db.add_all(rows)
    task.current_patch_version = new_version
    task.version += 1
    await _invalidate(db, task, f"Patch revised (version {new_version})", user.id)
    db.add(state.event(task.id, "patch_revised", user.id, patch_version=new_version, parent_version=version,
                       files=len(rows)))
    audit.record(db, "engineering.patch_revise", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id, details={"patch_version": new_version, "files": len(rows)})
    job = EngineeringJob(task_id=task.id, kind="review", workflow_key="engineering_review", status="queued",
                         task_version=task.version, snapshot_id=base_patch.snapshot_id,
                         plan_version=task.current_plan_version, patch_version=new_version, requested_by=user.id)
    db.add(job)
    await db.flush()
    await refresh_status(db, task)
    await db.commit()
    await db.refresh(patch)
    await db.refresh(job)
    wake()
    return patch, job


# --- decisions --------------------------------------------------------------------------------------------------------

async def decide(db: AsyncSession, user: User, task_id: uuid.UUID, *, decision: str, plan_version: int, patch_version: int,
                 comment: str, ip: str | None) -> ApprovalRecord:
    access = await task_access(db, user, task_id, "editor", lock=True)
    _editable(access)
    task = access.task
    if await _active_job(db, task.id):
        raise Conflict("A job is still running for this task")
    if task.status != "awaiting_approval":
        raise Conflict(f"Nothing is awaiting approval (status: {task.status})")
    if task.current_plan_version != plan_version or task.current_patch_version != patch_version:
        raise Conflict("The proposal changed since you reviewed it; review the current plan and patch versions")
    patch = await _patch_row(db, task.id, patch_version)
    if decision == "approved":
        checks = {r.kind: r.status for r in (await db.execute(select(PatchValidationResult).where(
            PatchValidationResult.patch_id == patch.id))).scalars()}
        if not checks:
            raise Conflict("The patch has not been validated yet")
        failed = [k for k in ("patch_integrity", "path_policy") if checks.get(k) != "passed"]
        if failed:
            raise Conflict(f"Validation failed ({', '.join(failed)}); the patch can't be approved")
        files = list((await db.execute(select(PatchFile).where(PatchFile.patch_id == patch.id))).scalars())
        fresh = await patch_freshness(db, access.project.id, patch, files)
        if fresh["status"] == "stale":
            raise Conflict(f"The patch is stale: {fresh['reason']}")
    record = ApprovalRecord(task_id=task.id, patch_id=patch.id, plan_version=plan_version, patch_version=patch_version,
                            patch_digest=patch.digest, decision=decision, comment=comment, decided_by=user.id)
    db.add(record)
    await db.flush()
    await refresh_status(db, task)
    db.add(state.event(task.id, decision, user.id, plan_version=plan_version, patch_version=patch_version,
                       simulated=patch.simulated))
    audit.record(db, f"engineering.{'approve' if decision == 'approved' else 'reject'}", actor_id=user.id, ip=ip,
                 workspace_id=access.project.workspace_id, target_type="engineering_task", target_id=task.id,
                 details={"plan_version": plan_version, "patch_version": patch_version, "digest": patch.digest})
    await db.commit()
    await db.refresh(record)
    return record


async def cancel_task(db: AsyncSession, user: User, task_id: uuid.UUID, *, ip: str | None) -> EngineeringTask:
    access = await task_access(db, user, task_id, "editor", lock=True)
    task = access.task
    if task.status == "cancelled":
        raise Conflict("This task is already cancelled")
    active = await _active_job(db, task.id)
    if active is not None and active.status == "queued":
        active.status, active.error, active.finished_at = "failed", "Cancelled", func.now()
    task.status = "cancelled"
    task.version += 1
    task.cancelled_at = func.now()
    await _invalidate(db, task, "Task cancelled", user.id)
    db.add(state.event(task.id, "cancelled", user.id))
    audit.record(db, "engineering.cancel", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="engineering_task", target_id=task.id)
    await db.commit()
    await db.refresh(task)
    return task


# --- history ------------------------------------------------------------------------------------------------------------

async def history(db: AsyncSession, user: User, task_id: uuid.UUID, *, before: int | None, limit: int) -> dict[str, Any]:
    await task_access(db, user, task_id)
    stmt = select(EngineeringTaskEvent).where(EngineeringTaskEvent.task_id == task_id)
    if before is not None:
        stmt = stmt.where(EngineeringTaskEvent.id < before)
    events = list((await db.execute(stmt.order_by(EngineeringTaskEvent.id.desc()).limit(limit + 1))).scalars())
    jobs = list((await db.execute(select(EngineeringJob).where(EngineeringJob.task_id == task_id)
                                  .order_by(EngineeringJob.created_at.desc()).limit(50))).scalars())
    approvals = list((await db.execute(select(ApprovalRecord).where(ApprovalRecord.task_id == task_id)
                                       .order_by(ApprovalRecord.decided_at.desc()).limit(50))).scalars())
    page = events[:limit]
    return {"events": page, "next_before": page[-1].id if len(events) > limit else None, "jobs": jobs,
            "approvals": approvals}
