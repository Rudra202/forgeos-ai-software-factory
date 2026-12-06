"""Workflow run operations with authorization and audit.

* Reading a run or its logs: any member of the project's workspace (others get 404).
* Starting, approving, rejecting, cancelling, retrying: editor or owner.
* Everything that queues work (start, retry, an approval that resumes a run) passes ``run_quotas.admit``.
* Approvals are recorded against a real user; nothing in forge-control can approve.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import Conflict, Forbidden, NotFound
from app.models import ROLE_RANK, TERMINAL_RUN_STATUSES, Approval, Project, RunEvent, StepRun, User, WorkflowRun
from app.repositories import runs as repo
from app.repositories.runs import RunAccess
from app.services import audit, run_quotas
from app.services.run_dispatcher import RunDispatcher
from app.services.tenancy import project_access

RUN_NOT_FOUND = "Run not found"


async def run_access(db: AsyncSession, user: User, run_id: uuid.UUID, minimum: str = "viewer",
                     *, lock: bool = False) -> RunAccess:
    access = await repo.get_run_for_user(db, user.id, run_id, lock=lock)
    if access is None:
        raise NotFound(RUN_NOT_FOUND)
    if ROLE_RANK[access.role] < ROLE_RANK[minimum]:
        raise Forbidden(f"This action requires the {minimum} role")
    return access


async def _run_access_project_first(db: AsyncSession, user: User, run_id: uuid.UUID) -> RunAccess:
    """Editor access to a run with its project row locked, then the run row locked.

    Lock order is always project -> run (start: project; delete_project: project -> runs). Taking the run
    first here would deadlock against a project delete, whose cascade needs the run row.
    """
    unlocked = await run_access(db, user, run_id, "editor")  # 404/403 before taking any lock
    await db.execute(select(Project.id).where(Project.id == unlocked.run.project_id).with_for_update())
    return await run_access(db, user, run_id, "editor", lock=True)


async def _admit(db: AsyncSession, run_or_project: WorkflowRun | Project, *, workspace_id: uuid.UUID,
                 user_id: uuid.UUID | None, settings: Settings) -> None:
    project_id = run_or_project.project_id if isinstance(run_or_project, WorkflowRun) else run_or_project.id
    await run_quotas.admit(db, run_quotas.Admission(project_id=project_id, workspace_id=workspace_id,
                                                    user_id=user_id), settings)


async def start_run(
    db: AsyncSession, user: User, project_id: uuid.UUID, *, workflow_key: str, task: str,
    dispatcher: RunDispatcher, provider_name: str, provider_simulated: bool, ip: str | None,
    settings: Settings,
) -> WorkflowRun:
    access = await project_access(db, user, project_id, "editor")
    if workflow_key not in dispatcher.registries.workflows:
        raise NotFound(f"Unknown workflow '{workflow_key}'")
    # Lock the project (order: project -> admission lock) and re-read its status, so a concurrent archive
    # either happens first (we refuse) or waits for this run to exist (and then cancels it).
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    await db.refresh(access.project)
    if access.project.status != "active":
        raise Conflict("Archived projects cannot start workflow runs")
    await _admit(db, access.project, workspace_id=access.project.workspace_id, user_id=user.id, settings=settings)
    definition = dispatcher.registries.workflows.get(workflow_key)

    run = WorkflowRun(
        project_id=project_id, workflow_key=definition.key, workflow_version=definition.version, task=task,
        status="queued", provider=provider_name, provider_simulated=provider_simulated, created_by=user.id,
    )
    db.add(run)
    await db.flush()
    for position, step in enumerate(definition.steps):
        db.add(StepRun(run_id=run.id, position=position, step_key=step.key, agent_key=step.agent_key,
                       title=step.title, requires_approval=step.requires_approval))
    db.add(RunEvent(run_id=run.id, level="info", message=f"Run queued by {user.display_name}"))
    audit.record(db, "run.start", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="run", target_id=run.id,
                 details={"project_id": str(project_id), "workflow": workflow_key, "provider": provider_name})
    await db.commit()
    await db.refresh(run)
    dispatcher.submit(run.id)
    return run


async def decide(
    db: AsyncSession, user: User, run_id: uuid.UUID, *, step_key: str, approve: bool, comment: str,
    dispatcher: RunDispatcher, ip: str | None, settings: Settings,
) -> WorkflowRun:
    access = await _run_access_project_first(db, user, run_id)
    run = access.run
    workspace_id = await _workspace_of(db, run)
    if run.status != "waiting_for_approval":
        raise Conflict(f"Run is not waiting for approval (status: {run.status})")
    if approve:
        # Approving resumes execution; archived projects run nothing new (like start and retry).
        # Rejecting and cancelling stop work, so they stay allowed.
        project = await db.get(Project, run.project_id)
        if project is not None and project.status != "active":
            raise Conflict("Archived projects cannot resume workflow runs; reject or cancel instead")
    steps = await repo.list_steps(db, run.id)
    step = next((s for s in steps if s.step_key == step_key), None)
    if step is None or step.status != "awaiting_approval":
        raise Conflict("That step is not awaiting approval")

    if approve and run.current_step_index < len(steps):
        # Approval re-queues the run, so it passes the same quotas as start and retry.
        await _admit(db, run, workspace_id=workspace_id, user_id=run.created_by, settings=settings)

    decision = "approved" if approve else "rejected"
    db.add(Approval(run_id=run.id, step_run_id=step.id, user_id=user.id, decision=decision, comment=comment))
    step.status = decision
    if approve:
        if run.current_step_index >= len(steps):
            run.status, run.finished_at = "completed", func.now()
        else:
            run.status = "queued"
    else:
        run.status, run.finished_at = "rejected", func.now()
        run.error = f"Rejected by {user.display_name}" + (f": {comment}" if comment else "")
        await db.execute(update(StepRun).where(StepRun.run_id == run.id, StepRun.status == "pending")
                         .values(status="cancelled"))
    db.add(RunEvent(run_id=run.id, step_key=step_key, level="info" if approve else "warning",
                    message=f"{decision.title()} by {user.display_name}" + (f": {comment}" if comment else "")))
    audit.record(db, f"run.{'approve' if approve else 'reject'}", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="run", target_id=run.id, details={"step": step_key, "comment": comment[:200]})
    await db.commit()
    await db.refresh(run)
    if run.status == "queued":
        dispatcher.submit(run.id)
    return run


async def cancel(db: AsyncSession, user: User, run_id: uuid.UUID, *, ip: str | None) -> WorkflowRun:
    access = await run_access(db, user, run_id, "editor", lock=True)
    run = access.run
    workspace_id = await _workspace_of(db, run)
    if run.status in TERMINAL_RUN_STATUSES:
        raise Conflict(f"Run already finished (status: {run.status})")
    if run.status == "running" and run.cancel_requested:
        return run  # already requested: repeating the request changes nothing and records nothing twice
    if run.status == "running":
        # The worker stops before the next step; the current agent call is allowed to finish.
        run.cancel_requested = True
        mode, message = "requested", f"Cancellation requested by {user.display_name}"
    else:
        run.status, run.cancel_requested, run.finished_at = "cancelled", True, func.now()
        await db.execute(update(StepRun).where(StepRun.run_id == run.id,
                                               StepRun.status.in_(("pending", "awaiting_approval")))
                         .values(status="cancelled"))
        mode, message = "immediate", f"Cancelled by {user.display_name}"
    db.add(RunEvent(run_id=run.id, level="warning", message=message))
    audit.record(db, "run.cancel", actor_id=user.id, ip=ip, workspace_id=workspace_id, target_type="run",
                 target_id=run.id, details={"mode": mode})
    await db.commit()
    await db.refresh(run)
    return run


async def retry(db: AsyncSession, user: User, run_id: uuid.UUID, *, dispatcher: RunDispatcher,
                ip: str | None, settings: Settings) -> WorkflowRun:
    """Re-queue a failed run from the step where it stopped.

    Steps before ``current_step_index`` keep their results (including approvals); the failed or
    interrupted step and everything after it are reset to ``pending``. Only ``failed`` runs qualify:
    rejected and cancelled runs reflect a human decision and must be started afresh. A run may be
    retried at most ``max_run_retries`` times, which also bounds how much its event log can grow.
    """
    access = await _run_access_project_first(db, user, run_id)
    run = access.run
    project = await db.get(Project, run.project_id)
    assert project is not None
    workspace_id = project.workspace_id
    if project.status != "active":
        raise Conflict("Archived projects cannot retry workflow runs")
    if run.status != "failed":
        raise Conflict(f"Only failed runs can be retried (status: {run.status})")
    if run.retry_count >= settings.max_run_retries:
        raise Conflict(f"Retry limit reached ({settings.max_run_retries}); start a new run instead")
    if run.workflow_key not in dispatcher.registries.workflows:
        raise Conflict(f"Workflow '{run.workflow_key}' is no longer registered")
    # Same guard as the dispatcher: persisted step rows must still match the definition, or the
    # re-queued run would fail again at once. Refuse up front so the caller can start a new run.
    definition = dispatcher.registries.workflows.get(run.workflow_key)
    if [s.key for s in definition.steps] != [st.step_key for st in await repo.list_steps(db, run.id)]:
        raise Conflict("Workflow definition changed since this run was created; start a new run")
    await _admit(db, run, workspace_id=workspace_id, user_id=run.created_by, settings=settings)
    from_index = run.current_step_index
    await db.execute(
        update(StepRun).where(StepRun.run_id == run.id, StepRun.position >= from_index)
        .values(status="pending", attempts=0, input=None, summary=None, output=None, error=None, simulated=False,
                started_at=None, finished_at=None)
    )
    run.status, run.error, run.finished_at, run.cancel_requested = "queued", None, None, False
    run.retry_count, run.last_retried_at = run.retry_count + 1, func.now()
    db.add(RunEvent(run_id=run.id, level="info",
                    message=f"Retry requested by {user.display_name} from step {from_index + 1}"))
    audit.record(db, "run.retry", actor_id=user.id, ip=ip, workspace_id=workspace_id, target_type="run",
                 target_id=run.id, details={"from_step_index": from_index, "retry_count": run.retry_count})
    await db.commit()
    await db.refresh(run)
    dispatcher.submit(run.id)
    return run


async def _workspace_of(db: AsyncSession, run: WorkflowRun) -> uuid.UUID:
    project = await db.get(Project, run.project_id)
    assert project is not None
    return project.workspace_id
