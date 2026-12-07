"""App Builder endpoints (all under /api/v1; mutations need the CSRF header). Generated code is never executed."""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Request, Response, status

from app.models import AppVersion, Project
from app.schemas.appbuilder import (
    AppCreate,
    AppCreated,
    AppListItem,
    AppOut,
    ChangeRequest,
    FileOut,
    RestoreRequest,
    StatusOut,
    VersionOut,
    VersionSummaryOut,
)
from app.schemas.tenancy import ProjectOut
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import appbuilder as service

router = APIRouter(tags=["app-builder"])
P = "/projects/{project_id}/app"


def _wake(request: Request):
    worker = request.app.state.appbuilder_worker
    return worker.wake if worker is not None else (lambda: None)


def _project(p: Project, role: str) -> ProjectOut:
    return ProjectOut(id=p.id, workspace_id=p.workspace_id, name=p.name, description=p.description, status=p.status,
                      role=role, created_at=p.created_at, updated_at=p.updated_at)


def _summary(v: AppVersion) -> VersionSummaryOut:
    return VersionSummaryOut.model_validate(v)


@router.get("/app-builder/status", response_model=StatusOut)
async def builder_status(request: Request, user: CurrentUser, settings: AppSettings) -> StatusOut:
    return StatusOut.model_validate(service.status_info(request.app.state.provider_selection, settings))


@router.get("/app-builder/apps", response_model=list[AppListItem])
async def list_apps(user: CurrentUser, db: DB) -> list[AppListItem]:
    return [AppListItem(project=_project(p, role), latest=_summary(v)) for p, role, v in await service.list_apps(db, user)]


@router.post("/app-builder/apps", response_model=AppCreated, status_code=status.HTTP_201_CREATED)
async def create_app(body: AppCreate, request: Request, user: CurrentUser, db: DB, client: Client,
                     settings: AppSettings) -> AppCreated:
    project, role, version = await service.create_app(db, user, workspace_id=body.workspace_id, name=body.name,
                                                      prompt=body.prompt, settings=settings, ip=client.ip,
                                                      wake=_wake(request))
    return AppCreated(project=_project(project, role), version=_summary(version))


@router.get(P, response_model=AppOut)
async def get_app(project_id: uuid.UUID, user: CurrentUser, db: DB) -> AppOut:
    d = await service.app_detail(db, user, project_id)
    active = next((v.version for v in d["versions"] if v.status in service.ACTIVE), None)
    return AppOut(project=_project(d["project"], d["role"]), current_version=d["current_version"],
                  active_version=active, versions=[_summary(v) for v in d["versions"]])


@router.post(P + "/versions", response_model=VersionSummaryOut, status_code=status.HTTP_202_ACCEPTED)
async def request_change(project_id: uuid.UUID, body: ChangeRequest, request: Request, user: CurrentUser, db: DB,
                         client: Client, settings: AppSettings) -> VersionSummaryOut:
    row = await service.request_change(db, user, project_id, prompt=body.prompt, base_version=body.base_version,
                                       settings=settings, ip=client.ip, wake=_wake(request))
    return _summary(row)


@router.get(P + "/versions/{version}", response_model=VersionOut)
async def get_version(project_id: uuid.UUID, version: int, user: CurrentUser, db: DB) -> VersionOut:
    v = await service.version_detail(db, user, project_id, version)
    files = [FileOut(path=f["path"], content=f["content"], size=len(f["content"].encode("utf-8"))) for f in v.files or []]
    return VersionOut(**_summary(v).model_dump(), files=files)


@router.post(P + "/versions/{version}/restore", response_model=VersionSummaryOut, status_code=status.HTTP_201_CREATED)
async def restore_version(project_id: uuid.UUID, version: int, body: RestoreRequest, user: CurrentUser, db: DB,
                          client: Client, settings: AppSettings) -> VersionSummaryOut:
    row = await service.restore(db, user, project_id, version, base_version=body.base_version, settings=settings,
                                ip=client.ip)
    return _summary(row)


@router.get(P + "/versions/{version}/download")
async def download_version(project_id: uuid.UUID, version: int, user: CurrentUser, db: DB, client: Client) -> Response:
    data, filename = await service.export_zip(db, user, project_id, version, ip=client.ip)
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
