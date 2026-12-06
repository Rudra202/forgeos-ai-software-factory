"""GitHub integration and repository snapshot endpoints (all under /api/v1).

Mutations go through the CSRF middleware like every other POST/PUT/DELETE. The callback is a GET
browser navigation protected by the single-use state; it always answers with a redirect to a fixed UI
path (never to a URL taken from the request).
"""

from __future__ import annotations

import uuid
from typing import Annotated

import json

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from forge_control.repository import InvalidRepoPath, normalize_repo_path

from app.core.errors import Conflict, NotFound
from app.models import GitHubConnection
from app.repositories import github as repo
from app.schemas.github import (
    ConnectionOut,
    ConnectStartOut,
    FileContentOut,
    GitHubStatusOut,
    LinkRepositoryIn,
    ProjectRepositoryOut,
    RepositoryOut,
    RepositoryUpdateIn,
    RepositoryPageOut,
    SnapshotFileOut,
    SnapshotOut,
    SnapshotRequestIn,
    TreeOut,
)
from app.security.deps import DB, AppSettings, Client, CurrentUser, OptionalUser
from app.services import github as service
from app.services import github_webhooks as webhooks
from app.services.github import CallbackFailed, GitHubIntegration

router = APIRouter(tags=["github"])


def _integration(request: Request) -> GitHubIntegration:
    return request.app.state.github


def _wake(request: Request):
    worker = request.app.state.ingestion_worker
    return worker.wake if worker is not None else (lambda: None)


def _snapshot_out(snapshot, linked, project_id) -> SnapshotOut:
    return SnapshotOut(
        id=snapshot.id, project_id=project_id, repository_full_name=f"{linked.owner}/{linked.name}",
        repository_active=linked.unlinked_at is None, requested_by=snapshot.requested_by,
        branch=snapshot.branch, commit_sha=snapshot.commit_sha, status=snapshot.status, error=snapshot.error,
        attempts=snapshot.attempts, file_count=snapshot.file_count, stored_bytes=snapshot.stored_bytes,
        archive_bytes=snapshot.archive_bytes, skipped=dict(snapshot.skipped or {}), simulated=snapshot.simulated,
        created_at=snapshot.created_at, started_at=snapshot.started_at, finished_at=snapshot.finished_at,
    )


async def _repository_out(db, linked) -> ProjectRepositoryOut:
    connection = await db.get(GitHubConnection, linked.connection_id) if linked.connection_id else None
    return ProjectRepositoryOut(
        id=linked.id, project_id=linked.project_id, connection_id=linked.connection_id,
        connection_status=connection.status if connection else None, github_repository_id=linked.github_repository_id,
        owner=linked.owner, name=linked.name, full_name=f"{linked.owner}/{linked.name}",
        default_branch=linked.default_branch, private=linked.private, html_url=linked.html_url,
        simulated=linked.simulated, auto_ingest=linked.auto_ingest, created_at=linked.created_at,
    )


# --- status and connections ---------------------------------------------------------------------

@router.get("/github/status", response_model=GitHubStatusOut)
async def github_status(request: Request, user: CurrentUser, settings: AppSettings) -> GitHubStatusOut:
    return GitHubStatusOut(**service.status(_integration(request), settings))


@router.get("/workspaces/{workspace_id}/github/connections", response_model=list[ConnectionOut])
async def list_connections(workspace_id: uuid.UUID, user: CurrentUser, db: DB) -> list[ConnectionOut]:
    return [ConnectionOut.model_validate(c) for c in await service.list_connections(db, user, workspace_id)]


@router.post("/workspaces/{workspace_id}/github/connect", response_model=ConnectStartOut)
async def start_connect(workspace_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                        settings: AppSettings) -> ConnectStartOut:
    url, expires_at = await service.start_connect(db, user, workspace_id, integration=_integration(request),
                                                  settings=settings, ip=client.ip)
    return ConnectStartOut(authorize_url=url, expires_at=expires_at)


@router.get("/github/callback", include_in_schema=False)
async def callback(
    request: Request, user: OptionalUser, db: DB, client: Client,
    state: Annotated[str | None, Query(max_length=128)] = None,
    code: Annotated[str | None, Query(max_length=256)] = None,
    installation_id: Annotated[str | None, Query(max_length=32)] = None,
    setup_action: Annotated[str | None, Query(max_length=32)] = None,
) -> RedirectResponse:
    if user is None:
        return RedirectResponse("/login?github=signin", status_code=status.HTTP_303_SEE_OTHER)
    try:
        workspace_id = await service.complete_callback(db, user, state=state, code=code, installation_id=installation_id,
                                                       integration=_integration(request), ip=client.ip)
    except CallbackFailed as exc:
        target = f"/workspaces/{exc.workspace_id}" if exc.workspace_id else "/dashboard"
        return RedirectResponse(f"{target}?github=error&reason={exc.reason}", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(f"/workspaces/{workspace_id}?github=connected", status_code=status.HTTP_303_SEE_OTHER)


@router.delete("/workspaces/{workspace_id}/github/connections/{connection_id}", response_model=ConnectionOut)
async def disconnect(workspace_id: uuid.UUID, connection_id: uuid.UUID, request: Request, user: CurrentUser, db: DB,
                     client: Client) -> ConnectionOut:
    connection = await service.disconnect(db, user, workspace_id, connection_id, integration=_integration(request),
                                          ip=client.ip)
    return ConnectionOut.model_validate(connection)


@router.get("/workspaces/{workspace_id}/github/connections/{connection_id}/repositories",
            response_model=RepositoryPageOut)
async def list_repositories(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, request: Request, user: CurrentUser, db: DB,
    page: Annotated[int, Query(ge=1, le=100)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> RepositoryPageOut:
    result = await service.list_repositories(db, user, workspace_id, connection_id, page=page, per_page=per_page,
                                             integration=_integration(request))
    return RepositoryPageOut(
        repositories=[RepositoryOut(id=r.id, owner=r.owner, name=r.name, full_name=r.full_name,
                                    default_branch=r.default_branch, private=r.private, html_url=r.html_url,
                                    updated_at=r.updated_at, archived=r.archived) for r in result.repositories],
        page=page, per_page=per_page, has_more=result.has_more, total_count=result.total_count)


# --- project repository ---------------------------------------------------------------------------

@router.get("/projects/{project_id}/repository", response_model=ProjectRepositoryOut | None)
async def get_project_repository(project_id: uuid.UUID, user: CurrentUser, db: DB) -> ProjectRepositoryOut | None:
    linked = await service.get_project_repository(db, user, project_id)
    return await _repository_out(db, linked) if linked else None


@router.put("/projects/{project_id}/repository", response_model=ProjectRepositoryOut)
async def link_repository(project_id: uuid.UUID, body: LinkRepositoryIn, request: Request, user: CurrentUser, db: DB,
                          client: Client) -> ProjectRepositoryOut:
    linked = await service.link_repository(db, user, project_id, connection_id=body.connection_id,
                                           repository_id=body.repository_id, integration=_integration(request),
                                           ip=client.ip, replace=body.replace, auto_ingest=body.auto_ingest)
    return await _repository_out(db, linked)


@router.patch("/projects/{project_id}/repository", response_model=ProjectRepositoryOut)
async def update_repository(project_id: uuid.UUID, body: RepositoryUpdateIn, user: CurrentUser, db: DB,
                            client: Client) -> ProjectRepositoryOut:
    linked = await service.update_repository(db, user, project_id, auto_ingest=body.auto_ingest, ip=client.ip)
    return await _repository_out(db, linked)


@router.delete("/projects/{project_id}/repository", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_repository(project_id: uuid.UUID, user: CurrentUser, db: DB, client: Client) -> Response:
    await service.unlink_repository(db, user, project_id, ip=client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/repository/snapshots", response_model=SnapshotOut)
async def request_snapshot(project_id: uuid.UUID, body: SnapshotRequestIn, request: Request, response: Response,
                           user: CurrentUser, db: DB, client: Client, settings: AppSettings) -> SnapshotOut:
    snapshot, created = await service.request_snapshot(db, user, project_id, branch=body.branch,
                                                       integration=_integration(request), settings=settings,
                                                       ip=client.ip, wake=_wake(request))
    response.status_code = status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK
    linked = await repo.get_project_repository(db, project_id)
    return _snapshot_out(snapshot, linked, project_id)


@router.get("/projects/{project_id}/repository/snapshots", response_model=list[SnapshotOut])
async def list_snapshots(project_id: uuid.UUID, user: CurrentUser, db: DB) -> list[SnapshotOut]:
    return [_snapshot_out(snap, linked, project_id) for snap, linked in await service.list_snapshots(db, user, project_id)]


# --- snapshots ------------------------------------------------------------------------------------

@router.get("/snapshots/{snapshot_id}", response_model=SnapshotOut)
async def get_snapshot(snapshot_id: uuid.UUID, user: CurrentUser, db: DB) -> SnapshotOut:
    access = await service.snapshot_access(db, user, snapshot_id)
    return _snapshot_out(access.snapshot, access.repository, access.project.id)


@router.post("/snapshots/{snapshot_id}/retry", response_model=SnapshotOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_snapshot(snapshot_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                         settings: AppSettings) -> SnapshotOut:
    access = await service.retry_snapshot(db, user, snapshot_id, integration=_integration(request), settings=settings,
                                          ip=client.ip, wake=_wake(request))
    return _snapshot_out(access.snapshot, access.repository, access.project.id)


def _path(value: str, *, allow_root: bool) -> str:
    try:
        return normalize_repo_path(value, allow_root=allow_root)
    except InvalidRepoPath:
        raise NotFound("File not found") from None


async def _completed(db, user, snapshot_id):
    access = await service.snapshot_access(db, user, snapshot_id)
    if access.snapshot.status != "completed":
        raise Conflict(f"Snapshot is not ready (status: {access.snapshot.status})")
    return access


@router.get("/snapshots/{snapshot_id}/tree", response_model=TreeOut)
async def snapshot_tree(
    snapshot_id: uuid.UUID, user: CurrentUser, db: DB,
    path: Annotated[str, Query(max_length=1024)] = "",
    after: Annotated[str | None, Query(max_length=1030, pattern=r"^[df]:.+$")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> TreeOut:
    """One page of a directory (subdirectories first, then files). Indexed lookups; never loads the whole tree."""
    await _completed(db, user, snapshot_id)
    base = _path(path, allow_root=True)
    if not await repo.directory_exists(db, snapshot_id, base):
        raise NotFound("Directory not found")
    directories, files, next_after = await repo.list_directory(db, snapshot_id, base, after=after, limit=limit)
    return TreeOut(path=base, directories=directories, next_after=next_after,
                   files=[SnapshotFileOut(path=f.path, size=f.size, sha256=f.sha256, content_status=f.content_status)
                          for f in files])


@router.get("/snapshots/{snapshot_id}/files", response_model=list[SnapshotFileOut])
async def snapshot_files(
    snapshot_id: uuid.UUID, user: CurrentUser, db: DB,
    prefix: Annotated[str, Query(max_length=1024)] = "",
    after: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[SnapshotFileOut]:
    await _completed(db, user, snapshot_id)
    rows = await repo.list_files(db, snapshot_id, prefix=_path(prefix, allow_root=True), after=after, limit=limit)
    return [SnapshotFileOut(path=r.path, size=r.size, sha256=r.sha256, content_status=r.content_status) for r in rows]


@router.get("/snapshots/{snapshot_id}/file", response_model=FileContentOut)
async def snapshot_file(snapshot_id: uuid.UUID, user: CurrentUser, db: DB,
                        path: Annotated[str, Query(min_length=1, max_length=1024)]) -> FileContentOut:
    await _completed(db, user, snapshot_id)
    row = await repo.get_file(db, snapshot_id, _path(path, allow_root=False))
    if row is None:
        raise NotFound("File not found")
    return FileContentOut(path=row.path, size=row.size, sha256=row.sha256, content_status=row.content_status,
                          content=row.content)


# --- webhooks ---------------------------------------------------------------------------------------

@router.post("/github/webhook", include_in_schema=False)
async def github_webhook(request: Request, db: DB, settings: AppSettings) -> JSONResponse:
    """GitHub App webhook. Authenticated by HMAC signature only (no session; exempt from the CSRF check)."""
    integration = _integration(request)
    secret = settings.github_webhook_secret
    if secret is None or not integration.enabled:
        raise NotFound("Not found")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > settings.github_webhook_max_body_bytes:
        return JSONResponse({"detail": "Payload too large"}, status_code=413)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > settings.github_webhook_max_body_bytes:
            return JSONResponse({"detail": "Payload too large"}, status_code=413)
    if not webhooks.verify_signature(secret.get_secret_value(), bytes(body), request.headers.get("x-hub-signature-256")):
        return JSONResponse({"detail": "Invalid signature"}, status_code=401)
    event = request.headers.get("x-github-event", "")
    delivery = request.headers.get("x-github-delivery", "")
    if not webhooks.EVENT_RE.match(event) or not webhooks.DELIVERY_RE.match(delivery):
        return JSONResponse({"detail": "Missing or invalid GitHub headers"}, status_code=400)
    try:
        payload = json.loads(bytes(body))
    except ValueError:
        return JSONResponse({"detail": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"detail": "Invalid payload"}, status_code=400)
    processed, outcome = await webhooks.handle(db, event=event, delivery_id=delivery, payload=payload,
                                               simulated=integration.selection.simulated, wake=_wake(request))
    return JSONResponse({"status": outcome}, status_code=202 if processed else 200)
