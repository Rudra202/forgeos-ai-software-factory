"""Database-backed attempt limits, counted from the audit log.

Used for registration (per client IP and globally) and failed "add member" lookups (per user). The audit
log is shared storage, so limits hold across restarts and across API processes, unlike the in-memory
login limiter. Callers take an advisory lock (``app.core.locks``) before the authoritative check and keep
it until they commit the audit row, so concurrent attempts are serialised and cannot all pass together.

Attempts refused *by the limit itself* are not recorded, so a blocked client cannot keep extending its
own lockout window; attempts refused for other reasons (e.g. email already registered) are.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog
from app.models.base import utcnow

_ANY = object()


async def retry_after(
    db: AsyncSession, *, actions: tuple[str, ...], limit: int, window_seconds: int,
    ip: str | None | object = _ANY, actor_id: uuid.UUID | None = None,
) -> int | None:
    """Seconds until another attempt is allowed, or None if under ``limit``.

    ``ip`` narrows the count to one client IP (``None`` = requests with no known IP, which share one
    bucket); omit it to count every client. ``actor_id`` narrows it to one user.
    """
    now = utcnow()
    conditions = [AuditLog.action.in_(actions), AuditLog.created_at > now - timedelta(seconds=window_seconds)]
    if ip is not _ANY:
        conditions.append(AuditLog.ip.is_(None) if ip is None else AuditLog.ip == ip)
    if actor_id is not None:
        conditions.append(AuditLog.actor_id == actor_id)
    count, oldest = (await db.execute(select(func.count(), func.min(AuditLog.created_at)).where(*conditions))).one()
    if count < limit or oldest is None:
        return None
    return max(1, int((oldest + timedelta(seconds=window_seconds) - now).total_seconds()) + 1)
