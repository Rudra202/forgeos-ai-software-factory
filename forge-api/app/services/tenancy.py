"""Workspace, membership and project operations with authorization.

Rules:
* Not a member  -> NotFound (404): the resource is undiscoverable.
* Member without the required role -> Forbidden (403).
* viewer: read; editor: + create/update projects; owner: + workspace settings, members, delete projects.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import locks
from app.core.config import Settings
from app.core.errors import Conflict, Forbidden, NotFound, TooManyRequests
from app.models import ROLE_RANK, Project, RunEvent, StepRun, User, WorkflowRun, Workspace, WorkspaceMember
from app.repositories import identity as identity_repo
from app.repositories import tenancy as repo
from app.repositories.tenancy import ProjectAccess, WorkspaceAccess
from app.security import attempt_limits
from app.services import audit

ARCHIVED_RUN_MESSAGE = "Cancelled: the project was archived"

WORKSPACE_NOT_FOUND = "Workspace not found"
PROJECT_NOT_FOUND = "Project not found"


def _require(role: str, minimum: str) -> None:
    if ROLE_RANK[role] < ROLE_RANK[minimum]:
        raise Forbidden(f"This action requires the {minimum} role")


async def workspace_access(db: AsyncSession, user: User, workspace_id: uuid.UUID, minimum: str = "viewer") -> WorkspaceAccess:
    access = await repo.get_workspace_for_user(db, user.id, workspace_id)
    if access is None:
        raise NotFound(WORKSPACE_NOT_FOUND)
    _require(access.role, minimum)
    return access


async def project_access(db: AsyncSession, user: User, project_id: uuid.UUID, minimum: str = "viewer") -> ProjectAccess:
    access = await repo.get_project_for_user(db, user.id, project_id)
    if access is None:
        raise NotFound(PROJECT_NOT_FOUND)
    _require(access.role, minimum)
    return access


# --- workspaces -------------------------------------------------------------------------------

async def create_workspace(db: AsyncSession, user: User, *, name: str, description: str, ip: str | None) -> Workspace:
    ws = Workspace(name=name, description=description, owner_id=user.id)
    db.add(ws)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="owner"))
    audit.record(db, "workspace.create", actor_id=user.id, ip=ip, workspace_id=ws.id, target_type="workspace", target_id=ws.id)
    await db.commit()
    await db.refresh(ws)
    return ws


async def update_workspace(
    db: AsyncSession, user: User, workspace_id: uuid.UUID, changes: dict, ip: str | None
) -> WorkspaceAccess:
    access = await workspace_access(db, user, workspace_id, "owner")
    for field, value in changes.items():
        setattr(access.workspace, field, value)
    audit.record(db, "workspace.update", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="workspace", target_id=workspace_id, details={"fields": sorted(changes)})
    await db.commit()
    await db.refresh(access.workspace)
    return access


# --- members ----------------------------------------------------------------------------------

MEMBER_LOOKUP_FAILED = "workspace.member_lookup_failed"
#: Deliberately does not say whether the email is registered (see SECURITY.md, account enumeration).
MEMBER_NOT_ADDED = ("Could not add a member with that email. They need a ForgeOS account first: "
                    "ask them to register, then try again.")


async def add_member(
    db: AsyncSession, user: User, workspace_id: uuid.UUID, *, email: str, role: str, ip: str | None,
    settings: Settings,
) -> tuple[User, str]:
    await workspace_access(db, user, workspace_id, "owner")
    # Every account owns a personal workspace, so any user can reach this endpoint: bound how fast one
    # account can probe which emails are registered. Failed lookups are counted from the audit log.
    limit = {"actions": (MEMBER_LOOKUP_FAILED,), "limit": settings.member_lookup_max_failures,
             "window_seconds": settings.member_lookup_window_seconds, "actor_id": user.id}
    if (wait := await attempt_limits.retry_after(db, **limit)) is not None:
        raise TooManyRequests("Too many failed member lookups. Try again later.", retry_after=wait)
    invitee = await identity_repo.get_user_by_email(db, email)
    if invitee is None:
        await locks.advisory_xact_lock(db, locks.MEMBER_LOOKUP)
        if (wait := await attempt_limits.retry_after(db, **limit)) is not None:
            raise TooManyRequests("Too many failed member lookups. Try again later.", retry_after=wait)
        # The email is not stored, only that a lookup failed.
        audit.record(db, MEMBER_LOOKUP_FAILED, actor_id=user.id, ip=ip, workspace_id=workspace_id)
        await db.commit()
        raise NotFound(MEMBER_NOT_ADDED)
    if await repo.get_membership(db, workspace_id, invitee.id) is not None:
        raise Conflict("User is already a member of this workspace")
    db.add(WorkspaceMember(workspace_id=workspace_id, user_id=invitee.id, role=role))
    audit.record(db, "workspace.member_add", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="user", target_id=invitee.id, details={"role": role})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict("User is already a member of this workspace") from None
    return invitee, role


async def remove_member(db: AsyncSession, user: User, workspace_id: uuid.UUID, member_id: uuid.UUID, ip: str | None) -> None:
    access = await workspace_access(db, user, workspace_id)
    is_self = member_id == user.id
    if not is_self:
        _require(access.role, "owner")
    if member_id == access.workspace.owner_id:
        raise Conflict("The workspace owner cannot be removed")
    membership = await repo.get_membership(db, workspace_id, member_id)
    if membership is None:
        raise NotFound("Member not found")
    await db.delete(membership)
    audit.record(db, "workspace.member_remove", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="user", target_id=member_id, details={"self": is_self})
    await db.commit()


# --- projects ---------------------------------------------------------------------------------

async def create_project(
    db: AsyncSession, user: User, workspace_id: uuid.UUID, *, name: str, description: str, ip: str | None
) -> ProjectAccess:
    access = await workspace_access(db, user, workspace_id, "editor")
    project = Project(workspace_id=workspace_id, name=name, description=description, created_by=user.id)
    db.add(project)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise Conflict("A project with this name already exists in the workspace") from None
    audit.record(db, "project.create", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="project", target_id=project.id, details={"name": name})
    await db.commit()
    await db.refresh(project)
    return ProjectAccess(project, access.role)


async def update_project(
    db: AsyncSession, user: User, project_id: uuid.UUID, changes: dict, ip: str | None
) -> ProjectAccess:
    access = await project_access(db, user, project_id, "editor")
    details: dict = {"fields": sorted(changes)}
    if changes.get("status") == "archived":
        # Lock order project -> runs (as everywhere). Re-read under the lock so a concurrent archive is seen.
        await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
        await db.refresh(access.project)
        if access.project.status == "active":
            details["runs"] = await _stop_runs_for_archive(db, project_id, user)
    for field, value in changes.items():
        setattr(access.project, field, value)
    audit.record(db, "project.update", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id, details=details)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict("A project with this name already exists in the workspace") from None
    await db.refresh(access.project)
    return access


async def _stop_runs_for_archive(db: AsyncSession, project_id: uuid.UUID, user: User) -> dict[str, int]:
    """Archiving runs nothing new. Caller holds the project row lock.

    * queued runs are cancelled at once (they never start; the scheduler also skips archived projects);
    * running runs get ``cancel_requested`` and stop before their next step (the current agent call
      finishes; the run ends ``cancelled``);
    * runs paused for approval stay paused: approving is refused for archived projects, rejecting and
      cancelling remain possible, so the human decision is not taken away.
    """
    queued = list((await db.execute(
        update(WorkflowRun).where(WorkflowRun.project_id == project_id, WorkflowRun.status == "queued")
        .values(status="cancelled", cancel_requested=True, error=ARCHIVED_RUN_MESSAGE, finished_at=func.now())
        .returning(WorkflowRun.id)
    )).scalars())
    if queued:
        await db.execute(update(StepRun).where(StepRun.run_id.in_(queued), StepRun.status == "pending")
                         .values(status="cancelled"))
    running = list((await db.execute(
        update(WorkflowRun)
        .where(WorkflowRun.project_id == project_id, WorkflowRun.status == "running",
               WorkflowRun.cancel_requested.is_(False))
        .values(cancel_requested=True)
        .returning(WorkflowRun.id)
    )).scalars())
    for run_id in queued:
        db.add(RunEvent(run_id=run_id, level="warning", message=f"{ARCHIVED_RUN_MESSAGE} by {user.display_name}"))
    for run_id in running:
        db.add(RunEvent(run_id=run_id, level="warning",
                        message=f"Cancellation requested: the project was archived by {user.display_name}"))
    return {"cancelled_queued": len(queued), "cancel_requested_running": len(running)}


async def delete_project(db: AsyncSession, user: User, project_id: uuid.UUID, *, confirm: str, ip: str | None) -> None:
    access = await project_access(db, user, project_id, "owner")
    if confirm != access.project.name:
        raise Conflict("Confirmation does not match the project name")
    # Lock order project -> runs, the same as run retry/approve, so the two can never deadlock.
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    # Deleting cascades to workflow runs. Never pull rows out from under a run a worker is executing.
    # Locking queued runs too stops a worker claiming one between this check and the delete: its claim
    # UPDATE waits for this transaction, then finds no row. Paused and finished runs are safe to delete.
    statuses = (await db.execute(
        select(WorkflowRun.status)
        .where(WorkflowRun.project_id == project_id, WorkflowRun.status.in_(("queued", "running")))
        .with_for_update()
    )).scalars().all()
    if running := statuses.count("running"):
        raise Conflict(f"Project has {running} running workflow run(s); cancel them and wait for them to stop "
                       "before deleting the project")
    workspace_id, name = access.project.workspace_id, access.project.name
    await db.delete(access.project)
    audit.record(db, "project.delete", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="project", target_id=project_id, details={"name": name})
    await db.commit()
