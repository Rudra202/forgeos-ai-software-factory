"""App Builder use cases: create an app from a prompt, request modifications, restore versions, export a ZIP.

Authorization reuses the project/workspace model (``tenancy.project_access``): non-members get 404, viewers can
read files and download, editors/owners can generate, modify and restore. Archived projects are read-only.

Concurrency: the project row is locked while a version is requested, at most one build per project is queued or
running (also a partial unique index), and a modification or restore must name the version the user is looking at
(``base_version``); if the app moved on meanwhile the request is refused (409) instead of overwriting newer work.
Restores create a NEW version that copies an older one, so history is never rewritten.

Agent builds (0012): every agent event is stored in ``app_build_events`` and polled with ``list_events`` (keyset on
``seq``). ``cancel`` ends a queued build at once, or asks a running build to stop at the next stage boundary.

Generated code is stored and exported only. Nothing here (or in the worker) executes it.
"""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from collections.abc import Callable
from typing import Any

from forge_control.appbuilder import STACK, STAGES, AgentOptions, AppFileError, files_from_json
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import Conflict, DomainError, NotFound, TooManyRequests
from app.models import AppBuildEvent, AppVersion, AuditLog, Project, User, WorkspaceMember
from app.security import attempt_limits
from app.services import audit
from app.services.tenancy import create_project, project_access, workspace_access

#: Audit actions that count toward ``app_builder_max_requests_per_hour`` (preview requests included).
REQUEST_ACTIONS = ("appbuilder.generate", "appbuilder.modify", "appbuilder.restore", "appbuilder.preview_start")
ACTIVE = ("queued", "running")
PREVIEW_UNAVAILABLE = ("Live preview is unavailable: running generated code needs an isolated sandbox (container or VM "
                       "with no network, no host access and resource limits), and no validated sandbox exists on this "
                       "host. ForgeOS never runs generated code in its own process. Download the ZIP and run it locally "
                       "(npm install && npm run dev).")


class Unprocessable(DomainError):
    status_code = 422


def max_model_calls(settings: Settings) -> int:
    """Upper bound of provider calls per build: understand+plan, generate, review (optional), improve rounds."""
    return AgentOptions(ai_review=settings.app_builder_ai_review,
                        max_improve_rounds=settings.app_builder_max_improve_rounds).max_model_calls


def status_info(provider_selection: Any, settings: Settings, preview_provider: Any) -> dict[str, Any]:
    simulated = bool(provider_selection.simulated)
    caps = preview_provider.capabilities()
    can_run = bool(caps.can_run())
    return {
        "mode": "demo" if simulated else "ai",
        "provider": "demo" if simulated else provider_selection.active,
        "model": None if simulated else getattr(provider_selection.provider, "model", None),
        "requested_provider": provider_selection.requested,
        "configuration_message": (
            "No AI provider is configured, so the App Builder runs in DEMO MODE: it produces a fixed, clearly labelled "
            "Next.js template and does not implement your description. To generate real code, set "
            "FORGE_LLM_PROVIDER=anthropic and FORGE_LLM_API_KEY in the API's .env and restart the API."
            + (f" (Current fallback reason: {provider_selection.fallback_reason}.)" if provider_selection.fallback_reason else "")
        ) if simulated else None,
        "stack": STACK,
        "preview_available": can_run,
        "preview_message": caps.reason if can_run else PREVIEW_UNAVAILABLE,
        "max_requests_per_hour": settings.app_builder_max_requests_per_hour,
        "agent": {"stages": list(STAGES), "ai_review": settings.app_builder_ai_review,
                  "max_improve_rounds": settings.app_builder_max_improve_rounds,
                  "max_model_calls": max_model_calls(settings)},
        "preview": {"provider": caps.provider, "available": can_run, "reason": caps.reason,
                    "missing": list(caps.missing)},
    }


async def rate_limit(db: AsyncSession, user: User, settings: Settings) -> None:
    """Per-user hourly limit over every App Builder request (builds, restores and previews)."""
    wait = await attempt_limits.retry_after(db, actions=REQUEST_ACTIONS, limit=settings.app_builder_max_requests_per_hour,
                                            window_seconds=3600, actor_id=user.id)
    if wait is not None:
        raise TooManyRequests("Too many App Builder requests. Try again later.", retry_after=wait)


async def _limits(db: AsyncSession, user: User, workspace_id: uuid.UUID, settings: Settings) -> None:
    await rate_limit(db, user, settings)
    active = (await db.execute(
        select(func.count(AppVersion.id)).join(Project, Project.id == AppVersion.project_id)
        .where(Project.workspace_id == workspace_id, AppVersion.status.in_(ACTIVE)))).scalar_one()
    if active >= settings.app_builder_max_active_per_workspace:
        raise TooManyRequests(f"This workspace already has {active} app builds in progress. Wait for one to finish.",
                              retry_after=30)


async def _current(db: AsyncSession, project_id: uuid.UUID) -> AppVersion | None:
    return (await db.execute(select(AppVersion).where(AppVersion.project_id == project_id,
                                                      AppVersion.status == "succeeded")
                             .order_by(AppVersion.version.desc()).limit(1))).scalars().first()


async def _next_version(db: AsyncSession, project_id: uuid.UUID) -> int:
    top = (await db.execute(select(func.max(AppVersion.version)).where(AppVersion.project_id == project_id))).scalar()
    return (top or 0) + 1


async def _lock_editable(db: AsyncSession, user: User, project_id: uuid.UUID) -> Project:
    access = await project_access(db, user, project_id, "editor")
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    await db.refresh(access.project)
    if access.project.status != "active":
        raise Conflict("Archived projects are read-only")
    active = (await db.execute(select(AppVersion.version).where(AppVersion.project_id == project_id,
                                                                AppVersion.status.in_(ACTIVE)))).scalar()
    if active is not None:
        raise Conflict(f"Version {active} is still being built. Wait for it to finish.")
    return access.project


async def create_app(db: AsyncSession, user: User, *, workspace_id: uuid.UUID, name: str, prompt: str,
                     settings: Settings, ip: str | None, wake: Callable[[], None],
                     selection: dict[str, Any] | None = None) -> tuple[Project, str, AppVersion]:
    """Create a project (existing project infrastructure) and queue version 1 from the description."""
    await workspace_access(db, user, workspace_id, "editor")
    await _limits(db, user, workspace_id, settings)
    access = await create_project(db, user, workspace_id, name=name, description=prompt[:2000], ip=ip)
    version = await _queue(db, user, access.project, kind="generate", prompt=prompt, base_version=None, ip=ip,
                           selection=selection)
    wake()
    return access.project, access.role, version


async def _queue(db: AsyncSession, user: User, project: Project, *, kind: str, prompt: str, base_version: int | None,
                 ip: str | None, source_version: int | None = None, selection: dict[str, Any] | None = None,
                 rebuild_of: int | None = None) -> AppVersion:
    row = AppVersion(project_id=project.id, version=await _next_version(db, project.id), kind=kind, status="queued",
                     stack=STACK, prompt=prompt, base_version=base_version,
                     source_version=source_version if source_version is not None else base_version, created_by=user.id,
                     usage={"selection": selection} if selection else {})
    db.add(row)
    await db.flush()
    details: dict[str, Any] = {"version": row.version}
    if row.source_version is not None and row.source_version != base_version:
        details["from"] = row.source_version
    if selection:
        details["selection"] = selection
    if rebuild_of is not None:
        details["rebuild_of"] = rebuild_of
    audit.record(db, f"appbuilder.{kind}", actor_id=user.id, ip=ip, workspace_id=project.workspace_id,
                 target_type="project", target_id=project.id, details=details)
    await db.commit()
    await db.refresh(row)
    return row


async def request_change(db: AsyncSession, user: User, project_id: uuid.UUID, *, prompt: str,
                         base_version: int | None, settings: Settings, ip: str | None,
                         wake: Callable[[], None], from_version: int | None = None,
                         selection: dict[str, Any] | None = None) -> AppVersion:
    """Queue a generation (no version yet) or a modification. ``base_version`` must be the current version (stale
    guard); ``from_version`` optionally selects an earlier succeeded version whose files the change builds on."""
    project = await _lock_editable(db, user, project_id)
    await _limits(db, user, project.workspace_id, settings)
    current = await _current(db, project_id)
    if current is None:
        if base_version is not None or from_version is not None:
            raise Conflict("This app has no generated version yet.")
        row = await _queue(db, user, project, kind="generate", prompt=prompt, base_version=None, ip=ip,
                           selection=selection)
    else:
        if base_version != current.version:
            raise Conflict(f"The app changed since you loaded it (current version is {current.version}). "
                           "Reload and try again.")
        source = current.version
        if from_version is not None and from_version != current.version:
            found = (await db.execute(select(AppVersion.version).where(
                AppVersion.project_id == project_id, AppVersion.version == from_version,
                AppVersion.status == "succeeded"))).scalar()
            if found is None:
                raise NotFound("The selected version does not exist or has no files")
            source = from_version
        row = await _queue(db, user, project, kind="modify", prompt=prompt, base_version=current.version, ip=ip,
                           source_version=source, selection=selection)
    wake()
    return row


async def rebuild(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, settings: Settings,
                  ip: str | None, wake: Callable[[], None], selection: dict[str, Any] | None = None) -> AppVersion:
    """Re-run a failed or cancelled build as a NEW version (the failed one is kept), optionally with another
    provider. Only the latest version can be rebuilt, and only while the app is still where it was built from."""
    project = await _lock_editable(db, user, project_id)
    row = (await db.execute(select(AppVersion).where(AppVersion.project_id == project_id,
                                                     AppVersion.version == version))).scalars().first()
    if row is None:
        raise NotFound("Version not found")
    if row.status not in ("failed", "cancelled") or row.kind == "restore":
        raise Conflict("Only a failed or cancelled build can be rebuilt")
    if await _next_version(db, project_id) != version + 1:
        raise Conflict("Only the latest version can be rebuilt. Request a change instead.")
    await _limits(db, user, project.workspace_id, settings)
    current = await _current(db, project_id)
    if row.kind == "generate":
        if current is not None:
            raise Conflict("This app already has a version. Request a change instead.")
        new = await _queue(db, user, project, kind="generate", prompt=row.prompt, base_version=None, ip=ip,
                           selection=selection, rebuild_of=version)
    else:
        if current is None or current.version != row.base_version:
            raise Conflict("The app changed since this build was requested. Request the change again.")
        new = await _queue(db, user, project, kind="modify", prompt=row.prompt, base_version=current.version, ip=ip,
                           source_version=row.source_version, selection=selection, rebuild_of=version)
    wake()
    return new


async def restore(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, base_version: int,
                  settings: Settings, ip: str | None) -> AppVersion:
    """Create a new version with the files of an earlier succeeded version (rollback without losing history)."""
    project = await _lock_editable(db, user, project_id)
    await _limits(db, user, project.workspace_id, settings)
    current = await _current(db, project_id)
    if current is None or base_version != current.version:
        raise Conflict("The app changed since you loaded it. Reload and try again.")
    source = (await db.execute(select(AppVersion).where(AppVersion.project_id == project_id,
                                                        AppVersion.version == version,
                                                        AppVersion.status == "succeeded"))).scalars().first()
    if source is None:
        raise NotFound("Version not found or it has no files")
    if source.version == current.version:
        raise Conflict("That version is already the current version.")
    current_paths = {f["path"] for f in current.files or []}
    source_files = {f["path"]: f["content"] for f in source.files or []}
    old = {f["path"]: f["content"] for f in current.files or []}
    row = AppVersion(project_id=project_id, version=await _next_version(db, project_id), kind="restore",
                     status="succeeded", stack=source.stack, prompt=f"Restore version {source.version}",
                     base_version=current.version, source_version=source.version, files=source.files,
                     changed_paths=sorted(p for p, c in source_files.items() if old.get(p) != c),
                     deleted_paths=sorted(current_paths - set(source_files)),
                     summary=f"Restored the files of version {source.version}.", provider=source.provider,
                     model=source.model, simulated=source.simulated, created_by=user.id,
                     stage="ready", progress=100, requirements=source.requirements, plan=source.plan,
                     inspection=source.inspection, review=source.review, improved=False, model_calls=0,
                     started_at=func.now(), finished_at=func.now())
    db.add(row)
    await db.flush()
    audit.record(db, "appbuilder.restore", actor_id=user.id, ip=ip, workspace_id=project.workspace_id,
                 target_type="project", target_id=project_id, details={"version": row.version, "from": source.version})
    await db.commit()
    await db.refresh(row)
    return row


async def list_apps(db: AsyncSession, user: User, limit: int = 100) -> list[tuple[Project, str, AppVersion]]:
    """Projects in the caller's workspaces that have App Builder versions, with their latest version row."""
    latest = (select(AppVersion.project_id, func.max(AppVersion.version).label("v"))
              .group_by(AppVersion.project_id).subquery())
    rows = await db.execute(
        select(Project, WorkspaceMember.role, AppVersion)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
        .join(latest, latest.c.project_id == Project.id)
        .join(AppVersion, (AppVersion.project_id == Project.id) & (AppVersion.version == latest.c.v))
        .where(WorkspaceMember.user_id == user.id)
        .order_by(AppVersion.created_at.desc()).limit(limit))
    return [(p, r, v) for p, r, v in rows.all()]


async def app_detail(db: AsyncSession, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    access = await project_access(db, user, project_id)
    versions = list((await db.execute(
        select(AppVersion).where(AppVersion.project_id == project_id).order_by(AppVersion.version.desc()).limit(200)
    )).scalars())
    current = next((v.version for v in versions if v.status == "succeeded"), None)
    return {"project": access.project, "role": access.role, "versions": versions, "current_version": current}


async def version_detail(db: AsyncSession, user: User, project_id: uuid.UUID, version: int) -> AppVersion:
    await project_access(db, user, project_id)
    row = (await db.execute(select(AppVersion).where(AppVersion.project_id == project_id,
                                                     AppVersion.version == version))).scalars().first()
    if row is None:
        raise NotFound("Version not found")
    return row


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "app"


async def export_zip(db: AsyncSession, user: User, project_id: uuid.UUID, version: int,
                     ip: str | None) -> tuple[bytes, str]:
    """Build a ZIP of one succeeded version. Paths are re-validated; entries are regular files under one folder."""
    access = await project_access(db, user, project_id)
    row = await version_detail(db, user, project_id, version)
    if row.status != "succeeded" or not row.files:
        raise Conflict("Only a successfully generated version can be downloaded")
    try:
        files = files_from_json(row.files)
    except AppFileError:
        raise Unprocessable("This version's files failed validation and cannot be exported") from None
    root = f"{_slug(access.project.name)}-v{row.version}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            info = zipfile.ZipInfo(f"{root}/{f.path}", date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16  # regular file, rw-r--r--: never a symlink or executable
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, f.content.encode("utf-8"))
    audit.record(db, "appbuilder.export", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id, details={"version": row.version})
    await db.commit()
    return buf.getvalue(), f"{root}.zip"


async def list_events(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, after: int,
                      limit: int) -> tuple[list[AppBuildEvent], int, bool]:
    """Events with ``seq > after`` in order. ``next_after`` is the last returned seq (or ``after``)."""
    row = await version_detail(db, user, project_id, version)
    events = list((await db.execute(select(AppBuildEvent).where(AppBuildEvent.version_id == row.id,
                                                                AppBuildEvent.seq > after)
                                    .order_by(AppBuildEvent.seq).limit(limit))).scalars())
    next_after = events[-1].seq if events else after
    return events, next_after, row.status not in ACTIVE


async def cancel(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, ip: str | None) -> AppVersion:
    """Cancel a queued build now, or ask a running build to stop at its next stage boundary (it then ends
    ``cancelled``; a model call already in flight is not interrupted but its result is discarded)."""
    access = await project_access(db, user, project_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects are read-only")
    row = await version_detail(db, user, project_id, version)
    if row.status not in ACTIVE:
        raise Conflict(f"Version {version} is not being built (status: {row.status}).")
    done = (await db.execute(update(AppVersion).where(AppVersion.id == row.id, AppVersion.status == "queued")
                             .values(status="cancelled", cancel_requested=True, error="Cancelled before the build started.",
                                     finished_at=func.now()).returning(AppVersion.id))).scalar()
    if done is None:
        result = await db.execute(update(AppVersion).where(AppVersion.id == row.id, AppVersion.status == "running")
                                  .values(cancel_requested=True).returning(AppVersion.id))
        if result.scalar() is None:
            await db.rollback()
            raise Conflict(f"Version {version} finished before it could be cancelled.")
    audit.record(db, "appbuilder.cancel", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id,
                 details={"version": version, "was": "queued" if done is not None else "running"})
    await db.commit()
    await db.refresh(row)
    return row


APPROVAL_ACTION = "appbuilder.approval"
APPROVAL_DECISIONS = ("approved", "changes_requested")


async def approval_state(db: AsyncSession, project_id: uuid.UUID, version: int) -> dict[str, Any]:
    """The latest reviewer decision on a version (``pending`` when none). Decisions are append-only audit rows, so
    the full approval history stays in the audit log and no schema change is needed."""
    row = (await db.execute(
        select(AuditLog, User.display_name).outerjoin(User, User.id == AuditLog.actor_id)
        .where(AuditLog.action == APPROVAL_ACTION, AuditLog.target_type == "project",
               AuditLog.target_id == str(project_id), AuditLog.details["version"].astext == str(version))
        .order_by(AuditLog.id.desc()).limit(1))).first()
    if row is None:
        return {"version": version, "decision": "pending", "note": None, "by": None, "at": None}
    log, name = row
    return {"version": version, "decision": log.details.get("decision", "pending"), "note": log.details.get("note"),
            "by": name, "at": log.created_at}


async def decide(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, decision: str,
                 note: str | None, expected: str | None, ip: str | None) -> dict[str, Any]:
    """Record an editor's approval (or a request for changes) on a succeeded version. Sign-off only: approval never
    runs, previews, installs or deploys the generated code; the ZIP export stays the only way code leaves ForgeOS."""
    if decision not in APPROVAL_DECISIONS:
        raise Unprocessable("Unknown decision")
    access = await project_access(db, user, project_id, "editor")
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    if access.project.status != "active":
        raise Conflict("Archived projects are read-only")
    row = await version_detail(db, user, project_id, version)
    if row.status != "succeeded" or not row.files:
        raise Conflict("Only a successfully generated version can be approved")
    current = await approval_state(db, project_id, version)
    if expected is not None and current["decision"] != expected:
        raise Conflict(f"Version {version} is now '{current['decision']}'. Reload and try again.")
    audit.record(db, APPROVAL_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id,
                 details={"version": version, "decision": decision, "note": note})
    await db.commit()
    return await approval_state(db, project_id, version)
