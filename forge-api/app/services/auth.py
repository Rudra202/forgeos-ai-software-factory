"""Registration, login, logout and session resolution."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import locks
from app.core.config import Settings
from app.core.errors import Conflict, TooManyRequests, Unauthorized
from app.models import User, UserSession, Workspace, WorkspaceMember
from app.models.base import utcnow
from app.repositories import identity as repo
from app.security import attempt_limits
from app.security.passwords import hash_password, needs_rehash, verify_password
from app.security.rate_limit import LoginRateLimiter
from app.security.tokens import hash_token, new_session_token
from app.services import audit

# Throttle last_seen_at writes so every request doesn't update the row.
_LAST_SEEN_RESOLUTION = timedelta(minutes=5)
#: Audit actions that count as registration attempts.
REGISTRATION_ACTIONS = ("auth.register", "auth.register_refused")
REGISTRATION_THROTTLED = "Too many registration attempts. Try again later."


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None
    user_agent: str | None


@dataclass(frozen=True)
class AuthResult:
    user: User
    token: str


def _new_session(db: AsyncSession, user: User, client: ClientInfo, settings: Settings) -> str:
    token = new_session_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=utcnow() + timedelta(hours=settings.session_ttl_hours),
            ip=client.ip,
            user_agent=(client.user_agent or "")[:255] or None,
        )
    )
    return token


async def _registration_wait(db: AsyncSession, client: ClientInfo, settings: Settings) -> int | None:
    """Seconds until this client may try to register again, or None. Checks the per-IP, then the global limit."""
    common = {"actions": REGISTRATION_ACTIONS, "window_seconds": settings.register_window_seconds}
    return (await attempt_limits.retry_after(db, limit=settings.register_max_per_ip, ip=client.ip, **common)
            or await attempt_limits.retry_after(db, limit=settings.register_max_global, **common))


async def register(
    db: AsyncSession, *, email: str, password: str, display_name: str, client: ClientInfo, settings: Settings
) -> AuthResult:
    # Cheap pre-check first, so a throttled client can't make us spend an Argon2 hash.
    if (wait := await _registration_wait(db, client, settings)) is not None:
        raise TooManyRequests(REGISTRATION_THROTTLED, retry_after=wait)
    password_hash = await asyncio.to_thread(hash_password, password)

    # Authoritative check under a lock held until commit: concurrent sign-ups are serialised, so they
    # can't all pass the count together. Every attempt that gets this far is recorded in the audit log.
    await locks.advisory_xact_lock(db, locks.REGISTRATION)
    if (wait := await _registration_wait(db, client, settings)) is not None:
        raise TooManyRequests(REGISTRATION_THROTTLED, retry_after=wait)
    if await repo.get_user_by_email(db, email) is not None:
        audit.record(db, "auth.register_refused", actor_id=None, ip=client.ip, details={"reason": "email_in_use"})
        await db.commit()
        # Registration necessarily reveals that an email is taken (there is no email-verification flow);
        # the attempt limits above bound how fast that can be probed. See SECURITY.md.
        raise Conflict("An account with this email already exists")
    user = User(email=email, display_name=display_name, password_hash=password_hash)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise Conflict("An account with this email already exists") from None

    # Every developer starts with a personal workspace they own.
    workspace = Workspace(name=f"{display_name}'s workspace"[:100], description="Personal workspace", owner_id=user.id)
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))

    token = _new_session(db, user, client, settings)
    audit.record(db, "auth.register", actor_id=user.id, ip=client.ip, target_type="user", target_id=user.id)
    audit.record(
        db, "workspace.create", actor_id=user.id, ip=client.ip, workspace_id=workspace.id,
        target_type="workspace", target_id=workspace.id, details={"personal": True},
    )
    await db.commit()
    return AuthResult(user=user, token=token)


async def login(
    db: AsyncSession, *, email: str, password: str, client: ClientInfo, settings: Settings, limiter: LoginRateLimiter
) -> AuthResult:
    keys = (f"email:{email}", f"ip:{client.ip or 'unknown'}")
    retry = limiter.retry_after(*keys)
    if retry is not None:
        raise TooManyRequests("Too many failed login attempts. Try again later.", retry_after=retry)

    user = await repo.get_user_by_email(db, email)
    valid = verify_password(user.password_hash if user else None, password)
    if not valid or user is None or not user.is_active:
        limiter.record_failure(*keys)
        audit.record(db, "auth.login_failed", actor_id=user.id if user else None, ip=client.ip,
                     details={"email_known": user is not None})
        await db.commit()
        raise Unauthorized("Invalid email or password")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    limiter.reset(keys[0])
    token = _new_session(db, user, client, settings)
    audit.record(db, "auth.login", actor_id=user.id, ip=client.ip, target_type="user", target_id=user.id)
    await db.commit()
    return AuthResult(user=user, token=token)


async def resolve_session(db: AsyncSession, token: str) -> tuple[UserSession, User] | None:
    now = utcnow()
    found = await repo.get_active_session(db, hash_token(token), now)
    if found is None:
        return None
    session, user = found
    if now - session.last_seen_at > _LAST_SEEN_RESOLUTION:
        session.last_seen_at = now
        await db.commit()
    return session, user


async def logout(db: AsyncSession, *, session: UserSession, user: User, client: ClientInfo) -> None:
    await repo.revoke_session(db, session.id, utcnow())
    audit.record(db, "auth.logout", actor_id=user.id, ip=client.ip, target_type="session", target_id=session.id)
    await db.commit()


async def logout_all(db: AsyncSession, *, user: User, client: ClientInfo) -> int:
    count = await repo.revoke_all_sessions(db, user.id, utcnow())
    audit.record(db, "auth.logout_all", actor_id=user.id, ip=client.ip, details={"revoked": count})
    await db.commit()
    return count
