"""App Builder endpoints (all under /api/v1; mutations need the CSRF header). Generated code is never executed."""

from __future__ import annotations

import uuid
from urllib.parse import quote

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response, status

from app.models import AppVersion, Project
from app.schemas.appbuilder import (
    AppCreate,
    AppCreated,
    AppListItem,
    ApprovalOut,
    ApprovalRequest,
    AppOut,
    ChangeRequest,
    EventOut,
    EventPage,
    FileOut,
    PreviewOut,
    RebuildRequest,
    RestoreRequest,
    StatusOut,
    VersionOut,
    VersionSummaryOut,
)
from app.schemas.tenancy import ProjectOut
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import ai_providers
from app.services import appbuilder as service
from app.services import appbuilder_preview as previews

router = APIRouter(tags=["app-builder"])
P = "/projects/{project_id}/app"
#: Version numbers are PostgreSQL INTEGERs: out-of-range values are a 422, never a database error.
Version = Annotated[int, Path(ge=1, le=2_147_483_647)]


def _wake(request: Request):
    worker = request.app.state.appbuilder_worker
    return worker.wake if worker is not None else (lambda: None)


def _selection(request: Request, body) -> dict | None:
    return ai_providers.validate_selection(getattr(request.app.state, "provider_pool", None), body.selection())


def _project(p: Project, role: str) -> ProjectOut:
    return ProjectOut(id=p.id, workspace_id=p.workspace_id, name=p.name, description=p.description, status=p.status,
                      role=role, created_at=p.created_at, updated_at=p.updated_at)


def _summary(v: AppVersion) -> VersionSummaryOut:
    return VersionSummaryOut.model_validate(v)


@router.get("/app-builder/status", response_model=StatusOut)
async def builder_status(request: Request, user: CurrentUser, settings: AppSettings) -> StatusOut:
    return StatusOut.model_validate(service.status_info(request.app.state.provider_selection, settings,
                                                        request.app.state.preview_provider))


@router.get("/app-builder/apps", response_model=list[AppListItem])
async def list_apps(user: CurrentUser, db: DB) -> list[AppListItem]:
    return [AppListItem(project=_project(p, role), latest=_summary(v)) for p, role, v in await service.list_apps(db, user)]


@router.post("/app-builder/apps", response_model=AppCreated, status_code=status.HTTP_201_CREATED)
async def create_app(body: AppCreate, request: Request, user: CurrentUser, db: DB, client: Client,
                     settings: AppSettings) -> AppCreated:
    project, role, version = await service.create_app(db, user, workspace_id=body.workspace_id, name=body.name,
                                                      prompt=body.prompt, settings=settings, ip=client.ip,
                                                      wake=_wake(request), selection=_selection(request, body))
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
                                       settings=settings, ip=client.ip, wake=_wake(request),
                                       from_version=body.from_version, selection=_selection(request, body))
    return _summary(row)


@router.post(P + "/versions/{version}/rebuild", response_model=VersionSummaryOut, status_code=status.HTTP_202_ACCEPTED)
async def rebuild_version(project_id: uuid.UUID, version: Version, request: Request, user: CurrentUser, db: DB,
                          client: Client, settings: AppSettings, body: RebuildRequest | None = None) -> VersionSummaryOut:
    """Rebuild a failed/cancelled latest version as a new version, optionally with another provider/model."""
    row = await service.rebuild(db, user, project_id, version, settings=settings, ip=client.ip, wake=_wake(request),
                                selection=_selection(request, body or RebuildRequest()))
    return _summary(row)


@router.get(P + "/versions/{version}", response_model=VersionOut)
async def get_version(project_id: uuid.UUID, version: Version, user: CurrentUser, db: DB) -> VersionOut:
    v = await service.version_detail(db, user, project_id, version)
    files = [FileOut(path=f["path"], content=f["content"], size=len(f["content"].encode("utf-8"))) for f in v.files or []]
    return VersionOut(**_summary(v).model_dump(), files=files, requirements=v.requirements or [], plan=v.plan,
                      inspection=v.inspection or [], review=v.review or [], improved=bool(v.improved),
                      approval=ApprovalOut.model_validate(await service.approval_state(db, project_id, version)))


@router.post(P + "/versions/{version}/approval", response_model=ApprovalOut)
async def decide_version(project_id: uuid.UUID, version: Version, body: ApprovalRequest, user: CurrentUser, db: DB,
                         client: Client) -> ApprovalOut:
    """Approve a generated version or request changes (sign-off only; generated code is never executed)."""
    return ApprovalOut.model_validate(await service.decide(db, user, project_id, version, decision=body.decision,
                                                           note=body.note, expected=body.expected, ip=client.ip))


@router.post(P + "/versions/{version}/restore", response_model=VersionSummaryOut, status_code=status.HTTP_201_CREATED)
async def restore_version(project_id: uuid.UUID, version: Version, body: RestoreRequest, user: CurrentUser, db: DB,
                          client: Client, settings: AppSettings) -> VersionSummaryOut:
    row = await service.restore(db, user, project_id, version, base_version=body.base_version, settings=settings,
                                ip=client.ip)
    return _summary(row)


@router.get(P + "/versions/{version}/download")
async def download_version(project_id: uuid.UUID, version: Version, user: CurrentUser, db: DB, client: Client) -> Response:
    data, filename = await service.export_zip(db, user, project_id, version, ip=client.ip)
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get(P + "/versions/{version}/events", response_model=EventPage)
async def version_events(project_id: uuid.UUID, version: Version, user: CurrentUser, db: DB,
                         after: int = Query(0, ge=0, le=2_147_483_647),
                         limit: int = Query(200, ge=1, le=500)) -> EventPage:
    events, next_after, done = await service.list_events(db, user, project_id, version, after=after, limit=limit)
    return EventPage(events=[EventOut.model_validate(e) for e in events], next_after=next_after, done=done)


@router.post(P + "/versions/{version}/cancel", response_model=VersionSummaryOut)
async def cancel_version(project_id: uuid.UUID, version: Version, user: CurrentUser, db: DB,
                         client: Client) -> VersionSummaryOut:
    return _summary(await service.cancel(db, user, project_id, version, ip=client.ip))


@router.post(P + "/versions/{version}/preview", response_model=PreviewOut, status_code=status.HTTP_201_CREATED)
async def start_preview(project_id: uuid.UUID, version: Version, request: Request, user: CurrentUser, db: DB,
                        client: Client, settings: AppSettings) -> PreviewOut:
    row = await previews.start(db, user, project_id, version, provider=request.app.state.preview_provider,
                               settings=settings, ip=client.ip)
    return PreviewOut.model_validate(row)


@router.get(P + "/preview", response_model=PreviewOut | None)
async def get_preview(project_id: uuid.UUID, request: Request, user: CurrentUser, db: DB) -> PreviewOut | None:
    row = await previews.current(db, user, project_id, provider=request.app.state.preview_provider)
    return PreviewOut.model_validate(row) if row is not None else None


@router.delete(P + "/preview", response_model=PreviewOut)
async def stop_preview(project_id: uuid.UUID, request: Request, user: CurrentUser, db: DB,
                       client: Client) -> PreviewOut:
    row = await previews.stop(db, user, project_id, provider=request.app.state.preview_provider, ip=client.ip)
    return PreviewOut.model_validate(row)
