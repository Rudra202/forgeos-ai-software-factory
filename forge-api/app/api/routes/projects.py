from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.schemas.tenancy import ProjectOut, ProjectUpdate
from app.security.deps import DB, Client, CurrentUser
from app.services import tenancy as service

from .workspaces import _project_out

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: uuid.UUID, user: CurrentUser, db: DB) -> ProjectOut:
    access = await service.project_access(db, user, project_id)
    return _project_out(access.project, access.role)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(project_id: uuid.UUID, body: ProjectUpdate, user: CurrentUser, db: DB, client: Client) -> ProjectOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    access = await service.update_project(db, user, project_id, changes, client.ip)
    return _project_out(access.project, access.role)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    client: Client,
    confirm: Annotated[str, Query(min_length=1, max_length=100, description="Must equal the project name")],
) -> Response:
    await service.delete_project(db, user, project_id, confirm=confirm, ip=client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
