from __future__ import annotations

import uuid

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.models import Workspace
from app.repositories import tenancy as repo
from app.schemas.tenancy import (
    AuditEntryOut,
    MemberAdd,
    MemberOut,
    ProjectCreate,
    ProjectOut,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspaceUpdate,
)
from app.schemas.team import ActivityPage, ActivitySource, MemberRoleUpdate
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import audit
from app.services import team
from app.services import tenancy as service

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _ws_out(ws: Workspace, role: str, project_count: int | None = None) -> WorkspaceOut:
    return WorkspaceOut(
        id=ws.id, name=ws.name, description=ws.description, owner_id=ws.owner_id, role=role,
        project_count=project_count, created_at=ws.created_at, updated_at=ws.updated_at,
    )


def _project_out(p, role: str) -> ProjectOut:
    return ProjectOut(
        id=p.id, workspace_id=p.workspace_id, name=p.name, description=p.description, status=p.status,
        role=role, created_at=p.created_at, updated_at=p.updated_at,
    )


@router.get("", response_model=list[WorkspaceOut])
async def list_workspaces(user: CurrentUser, db: DB) -> list[WorkspaceOut]:
    return [_ws_out(ws, role, n) for ws, role, n in await repo.list_workspaces_for_user(db, user.id)]


@router.post("", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(body: WorkspaceCreate, user: CurrentUser, db: DB, client: Client) -> WorkspaceOut:
    ws = await service.create_workspace(db, user, name=body.name, description=body.description, ip=client.ip)
    return _ws_out(ws, "owner", 0)


@router.get("/{workspace_id}", response_model=WorkspaceOut)
async def get_workspace(workspace_id: uuid.UUID, user: CurrentUser, db: DB) -> WorkspaceOut:
    access = await service.workspace_access(db, user, workspace_id)
    return _ws_out(access.workspace, access.role)


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
async def update_workspace(
    workspace_id: uuid.UUID, body: WorkspaceUpdate, user: CurrentUser, db: DB, client: Client
) -> WorkspaceOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    access = await service.update_workspace(db, user, workspace_id, changes, client.ip)
    return _ws_out(access.workspace, access.role)


@router.get("/{workspace_id}/members", response_model=list[MemberOut])
async def list_members(workspace_id: uuid.UUID, user: CurrentUser, db: DB) -> list[MemberOut]:
    await service.workspace_access(db, user, workspace_id)
    return [
        MemberOut(user_id=u.id, email=u.email, display_name=u.display_name, role=role)
        for u, role in await repo.list_members(db, workspace_id)
    ]


@router.post("/{workspace_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
async def add_member(workspace_id: uuid.UUID, body: MemberAdd, user: CurrentUser, db: DB, client: Client,
                     settings: AppSettings) -> MemberOut:
    invitee, role = await service.add_member(db, user, workspace_id, email=body.email, role=body.role, ip=client.ip,
                                             settings=settings)
    return MemberOut(user_id=invitee.id, email=invitee.email, display_name=invitee.display_name, role=role)


@router.delete("/{workspace_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    workspace_id: uuid.UUID, member_id: uuid.UUID, user: CurrentUser, db: DB, client: Client
) -> Response:
    await service.remove_member(db, user, workspace_id, member_id, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{workspace_id}/members/{member_id}", response_model=MemberOut)
async def change_member_role(workspace_id: uuid.UUID, member_id: uuid.UUID, body: MemberRoleUpdate, user: CurrentUser,
                             db: DB, client: Client) -> MemberOut:
    """Owner only. The workspace owner is never demoted and ownership is never granted here (409 / 422)."""
    member, role = await team.change_role(db, user, workspace_id, member_id, body.role, client.ip)
    return MemberOut(user_id=member.id, email=member.email, display_name=member.display_name, role=role)


@router.get("/{workspace_id}/activity", response_model=ActivityPage)
async def workspace_activity(
    workspace_id: uuid.UUID, user: CurrentUser, db: DB,
    limit: Annotated[int, Query(ge=1, le=team.MAX_LIMIT)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    source: Annotated[list[ActivitySource] | None, Query()] = None,
) -> ActivityPage:
    """Any member: audit, workflow-run, engineering and App Builder activity of this workspace, newest first."""
    page = await team.activity(db, user, workspace_id, limit=limit, cursor=cursor,
                               sources=tuple(source) if source else None)
    return ActivityPage.model_validate(page)


@router.get("/{workspace_id}/projects", response_model=list[ProjectOut])
async def list_projects(workspace_id: uuid.UUID, user: CurrentUser, db: DB) -> list[ProjectOut]:
    access = await service.workspace_access(db, user, workspace_id)
    return [_project_out(p, access.role) for p in await repo.list_projects_for_user(db, user.id, workspace_id)]


@router.post("/{workspace_id}/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    workspace_id: uuid.UUID, body: ProjectCreate, user: CurrentUser, db: DB, client: Client
) -> ProjectOut:
    access = await service.create_project(
        db, user, workspace_id, name=body.name, description=body.description, ip=client.ip
    )
    return _project_out(access.project, access.role)


@router.get("/{workspace_id}/audit", response_model=list[AuditEntryOut])
async def workspace_audit(workspace_id: uuid.UUID, user: CurrentUser, db: DB) -> list[AuditEntryOut]:
    await service.workspace_access(db, user, workspace_id, "owner")
    return [AuditEntryOut.model_validate(e) for e in await audit.list_for_workspace(db, workspace_id)]
