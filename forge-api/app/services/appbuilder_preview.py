"""App Builder preview lifecycle: request, read, stop, expire.

The provider comes from ``forge_control.appbuilder.build_preview_provider`` (setting
``app_builder_preview_provider``). Only a provider whose ``capabilities().can_run()`` is true may be asked to start
anything. That requires a validated isolation runtime (no network egress, no host filesystem or credentials,
resource limits, loopback-only port). None exists on this host, so a preview request is recorded as ``blocked``
with the provider's reason and the concrete missing prerequisites, and nothing is executed: not in the API process,
not on the host, not anywhere.

Safety rules that hold even for a future validated provider:
* Same authorization as the rest of the App Builder (non-member 404, viewer read-only, archived 409 on start).
* Preview IDs are random UUIDv4 values; a preview is only ever looked up through its project, after the access check.
* A provider-returned URL is accepted only if it is ``http`` on a loopback host with an explicit port; anything else
  fails the preview and the URL is never shown. Internal handles and paths are never returned.
* One live preview per project: starting a new one stops the previous one. Live previews expire after
  ``app_builder_preview_ttl_seconds`` (lazy on read and in the worker's sweep). After an API restart, live previews
  are stopped.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from forge_control.appbuilder import AppFileError, PreviewUnavailable, files_from_json
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import Conflict, NotFound
from app.models import AppPreview, AppVersion, User
from app.services import audit
from app.services.appbuilder import rate_limit
from app.services.tenancy import project_access

log = logging.getLogger("forgeos.appbuilder.preview")

LIVE = ("queued", "starting", "running")
EXPIRED_REASON = "The preview expired and was stopped."
RESTART_REASON = "The API restarted, so the preview was stopped."


def safe_preview_url(url: Any) -> str | None:
    """Accept only ``http://<loopback>:<port>/...`` without credentials; otherwise ``None``."""
    if not isinstance(url, str) or len(url) > 200:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.username or parts.password or port is None or not 1024 <= port <= 65535:
        return None
    host = parts.hostname or ""
    if host == "localhost":
        return url
    try:
        return url if ipaddress.ip_address(host).is_loopback else None
    except ValueError:
        return None


def _now() -> datetime:
    return datetime.now(UTC)


async def _latest(db: AsyncSession, project_id: uuid.UUID) -> AppPreview | None:
    return (await db.execute(select(AppPreview).where(AppPreview.project_id == project_id)
                             .order_by(AppPreview.created_at.desc(), AppPreview.id).limit(1))).scalars().first()


async def _stop_live(db: AsyncSession, provider: Any, row: AppPreview, *, status: str, reason: str | None) -> None:
    if row.status in LIVE:
        try:
            await asyncio.to_thread(provider.stop, str(row.id))
        except Exception:  # noqa: BLE001 - stopping is best effort; the record still ends
            log.exception("Preview %s: provider stop failed", row.id)
    row.status, row.url, row.stopped_at = status, None, _now()
    if reason:
        row.reason = reason


async def start(db: AsyncSession, user: User, project_id: uuid.UUID, version: int, *, provider: Any,
                settings: Settings, ip: str | None) -> AppPreview:
    access = await project_access(db, user, project_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects are read-only")
    await rate_limit(db, user, settings)
    row = (await db.execute(select(AppVersion).where(AppVersion.project_id == project_id,
                                                     AppVersion.version == version))).scalars().first()
    if row is None:
        raise NotFound("Version not found")
    if row.status != "succeeded" or not row.files:
        raise Conflict("Only a successfully generated version can be previewed")
    previous = await _latest(db, project_id)
    if previous is not None and previous.status in LIVE:
        await _stop_live(db, provider, previous, status="stopped", reason="Replaced by a newer preview.")

    caps = provider.capabilities()
    preview = AppPreview(id=uuid.uuid4(), project_id=project_id, version=version, provider=caps.provider,
                         missing=list(caps.missing), created_by=user.id)
    if not caps.can_run():
        preview.status, preview.reason = "blocked", caps.reason
    else:
        preview.status, preview.reason = "starting", None
    db.add(preview)
    audit.record(db, "appbuilder.preview_start", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id,
                 details={"version": version, "preview_id": str(preview.id), "status": preview.status})
    await db.commit()
    if preview.status == "blocked":
        await db.refresh(preview)
        return preview

    # Only reachable with a provider that reports a validated, fully isolated runtime.
    ttl = settings.app_builder_preview_ttl_seconds
    try:
        files = files_from_json(row.files)
        url = await asyncio.to_thread(provider.start, files, preview_id=str(preview.id), ttl_s=ttl)
        checked = safe_preview_url(url)
        if checked is None:
            await asyncio.to_thread(provider.stop, str(preview.id))
            preview.status, preview.reason = "failed", "The preview runtime returned an unsafe address; it was stopped."
        else:
            preview.status, preview.url, preview.expires_at = "running", checked, _now() + timedelta(seconds=ttl)
    except PreviewUnavailable as exc:
        preview.status, preview.reason = "failed", str(exc)[:500]
    except AppFileError:
        preview.status, preview.reason = "failed", "This version's files failed validation."
    except Exception as exc:  # noqa: BLE001 - never leak runtime details
        log.exception("Preview %s failed to start", preview.id)
        preview.status, preview.reason = "failed", f"The preview could not be started ({type(exc).__name__})."
    await db.commit()
    await db.refresh(preview)
    return preview


async def current(db: AsyncSession, user: User, project_id: uuid.UUID, *, provider: Any) -> AppPreview | None:
    await project_access(db, user, project_id)
    row = await _latest(db, project_id)
    if row is not None and row.status in LIVE and row.expires_at is not None and row.expires_at <= _now():
        await _stop_live(db, provider, row, status="expired", reason=EXPIRED_REASON)
        await db.commit()
        await db.refresh(row)
    return row


async def stop(db: AsyncSession, user: User, project_id: uuid.UUID, *, provider: Any, ip: str | None) -> AppPreview:
    """Stop the project's latest preview. Allowed on archived projects too: stopping only reduces exposure."""
    access = await project_access(db, user, project_id, "editor")
    row = await _latest(db, project_id)
    if row is None:
        raise NotFound("No preview for this app")
    if row.status not in ("stopped", "expired"):
        await _stop_live(db, provider, row, status="stopped", reason=None)
        audit.record(db, "appbuilder.preview_stop", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                     target_type="project", target_id=project_id, details={"preview_id": str(row.id)})
    await db.commit()
    await db.refresh(row)
    return row


def sweep(session: Session, provider: Any, *, restart: bool = False) -> list[str]:
    """End live previews whose TTL passed (or every live preview after a restart). Returns the IDs ended."""
    q = select(AppPreview).where(AppPreview.status.in_(LIVE))
    if not restart:
        q = q.where(AppPreview.expires_at.is_not(None), AppPreview.expires_at <= _now())
    rows = list(session.scalars(q.with_for_update(skip_locked=True)))
    for row in rows:
        try:
            provider.stop(str(row.id))
        except Exception:  # noqa: BLE001
            log.exception("Preview %s: provider stop failed during sweep", row.id)
    if rows:
        session.execute(update(AppPreview).where(AppPreview.id.in_([r.id for r in rows]))
                        .values(status="stopped" if restart else "expired", url=None, stopped_at=_now(),
                                reason=RESTART_REASON if restart else EXPIRED_REASON))
    session.commit()
    return [str(r.id) for r in rows]
