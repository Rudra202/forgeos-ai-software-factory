"""GitHub integration use cases with authorization, rate limiting and audit.

Roles (per workspace; non-members always get 404):
* viewer: see connections, linked repositories, snapshots, trees and file contents;
* editor: + list a connection's repositories, link a repository to a project, request/retry snapshots;
* owner: + connect and disconnect GitHub for the workspace.

Trust rules:
* The callback's ``installation_id`` is never trusted on its own: the OAuth ``code`` is exchanged for a
  short-lived user token and the installation must appear in *that user's* installations. The user token
  is revoked right away and never stored.
* The callback ``state`` is random, single-use, bound to the user and workspace, expires quickly and is
  stored only as a hash.
* A repository id from the client is linked only after GitHub confirms the connection's installation can
  read it. Repository names or URLs are never accepted as proof.
* Every GitHub call is rate-limited per user; errors reaching the client are generic.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, TypeVar

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import Conflict, Forbidden, NotFound, TooManyRequests, UpstreamUnavailable
from app.integrations.github import (
    READ_ONLY_PERMISSIONS,
    GitHubAuthError,
    GitHubError,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubSelection,
)
from app.models import (
    ROLE_RANK,
    GitHubConnection,
    GitHubOAuthState,
    Project,
    ProjectRepository,
    RepositorySnapshot,
    User,
)
from app.models.base import utcnow
from app.repositories import github as repo
from app.repositories.github import SnapshotAccess
from app.security import attempt_limits
from app.security.rate_limit import RequestRateLimiter
from app.services import audit
from app.services.github_tokens import ConnectionRevoked, InstallationTokens
from app.services.tenancy import project_access, workspace_access

T = TypeVar("T")

SNAPSHOT_NOT_FOUND = "Snapshot not found"
SNAPSHOT_REQUEST_ACTION = "repository.snapshot_request"
_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")


@dataclass
class GitHubIntegration:
    """Everything the GitHub use cases need, built once per app (``app.state.github``)."""

    selection: GitHubSelection
    tokens: InstallationTokens | None
    limiter: RequestRateLimiter

    @property
    def enabled(self) -> bool:
        return self.selection.provider is not None and self.tokens is not None


def _require_enabled(integration: GitHubIntegration) -> None:
    if not integration.enabled:
        raise Conflict("GitHub integration is not enabled on this ForgeOS server")


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("ascii")).hexdigest()


def _rate_limit(integration: GitHubIntegration, user: User) -> None:
    if (wait := integration.limiter.hit(f"user:{user.id}")) is not None:
        raise TooManyRequests("Too many GitHub requests. Try again shortly.", retry_after=wait)


def _domain_error(exc: GitHubError) -> Exception:
    """Map a GitHub error to a safe API error (generic messages; nothing from GitHub's response)."""
    if isinstance(exc, GitHubRateLimited):
        return TooManyRequests("GitHub rate limit reached. Try again later.", retry_after=exc.retry_after)
    if isinstance(exc, GitHubNotFound):
        return NotFound("Not found on GitHub, or not accessible to this GitHub connection")
    if isinstance(exc, GitHubAuthError):
        return Conflict("GitHub refused the request; the connection may need to be reconnected")
    return UpstreamUnavailable("GitHub is unavailable. Try again later.")


async def _call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run a blocking provider call off the event loop and map GitHub errors to safe API errors."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except GitHubError as exc:
        raise _domain_error(exc) from None


async def _with_token(db: AsyncSession, integration: GitHubIntegration, connection: GitHubConnection,
                      fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Call ``fn(token, ...)``. If GitHub rejects a cached token (401, e.g. revoked before expiry), drop it,
    mint a fresh one and retry once; if minting then fails the connection is marked revoked (409)."""
    token = await _token(db, integration, connection)
    try:
        return await asyncio.to_thread(fn, token, *args, **kwargs)
    except GitHubAuthError as exc:
        if exc.http_status != 401:
            raise _domain_error(exc) from None
    except GitHubError as exc:
        raise _domain_error(exc) from None
    await integration.tokens.forget(db, connection)  # type: ignore[union-attr]
    return await _call(fn, await _token(db, integration, connection), *args, **kwargs)


async def _token(db: AsyncSession, integration: GitHubIntegration, connection: GitHubConnection) -> str:
    try:
        return await integration.tokens.get(db, connection)  # type: ignore[union-attr]
    except ConnectionRevoked as exc:
        raise Conflict(str(exc)) from None
    except GitHubRateLimited as exc:
        raise TooManyRequests("GitHub rate limit reached. Try again later.", retry_after=exc.retry_after) from None
    except GitHubError:
        raise UpstreamUnavailable("GitHub is unavailable. Try again later.") from None


# --- status ----------------------------------------------------------------------------------------

def status(integration: GitHubIntegration, settings: Settings) -> dict[str, Any]:
    sel = integration.selection
    return {
        "mode": sel.mode, "enabled": integration.enabled, "simulated": sel.simulated, "reason": sel.reason,
        "permissions": dict(READ_ONLY_PERMISSIONS),
        # Where the browser may be sent to authorize (GitHub.com or a GitHub Enterprise Server); None in
        # mock mode, whose authorization URL is this server's own callback.
        "authorize_origin": settings.github_web_url if sel.mode == "app" else None,
        "webhooks_enabled": settings.github_webhook_secret is not None and integration.enabled,
        "limits": {"max_archive_bytes": settings.ingest_max_archive_bytes, "max_files": settings.ingest_max_files,
                   "max_file_bytes": settings.ingest_max_file_bytes, "max_total_bytes": settings.ingest_max_total_bytes,
                   "requests_per_minute": settings.github_requests_per_minute,
                   "snapshot_requests_per_hour": settings.ingest_max_requests_per_hour},
    }


# --- connection lifecycle ----------------------------------------------------------------------------

async def start_connect(db: AsyncSession, user: User, workspace_id: uuid.UUID, *, integration: GitHubIntegration,
                        settings: Settings, ip: str | None) -> tuple[str, datetime]:
    _require_enabled(integration)
    await workspace_access(db, user, workspace_id, "owner")
    _rate_limit(integration, user)
    state = secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(seconds=settings.github_state_ttl_seconds)
    # Housekeeping: this user's expired or used states are no longer useful.
    await db.execute(delete(GitHubOAuthState).where(GitHubOAuthState.user_id == user.id,
                                                    (GitHubOAuthState.expires_at < utcnow())
                                                    | GitHubOAuthState.used_at.is_not(None)))
    db.add(GitHubOAuthState(state_hash=_hash_state(state), user_id=user.id, workspace_id=workspace_id,
                            expires_at=expires_at))
    audit.record(db, "github.connect_start", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="workspace", target_id=workspace_id)
    await db.commit()
    return integration.selection.provider.authorize_url(state), expires_at  # type: ignore[union-attr]


class CallbackFailed(Exception):
    """Ends the callback with a redirect carrying a fixed reason code (never reflected input)."""

    def __init__(self, reason: str, workspace_id: uuid.UUID | None = None) -> None:
        super().__init__(reason)
        self.reason, self.workspace_id = reason, workspace_id


async def complete_callback(db: AsyncSession, user: User, *, state: str | None, code: str | None,
                            installation_id: str | None, integration: GitHubIntegration,
                            ip: str | None) -> uuid.UUID:
    """Verify and record a connection. Returns the workspace id; raises ``CallbackFailed`` otherwise."""
    if not integration.enabled:
        raise CallbackFailed("disabled")
    if not state or not _STATE_RE.match(state):
        raise CallbackFailed("invalid_state")
    if integration.limiter.hit(f"user:{user.id}") is not None:
        raise CallbackFailed("rate_limited")
    # Consume the state atomically: single use, unexpired, and only by the user who started the flow.
    workspace_id = (await db.execute(
        update(GitHubOAuthState)
        .where(GitHubOAuthState.state_hash == _hash_state(state), GitHubOAuthState.used_at.is_(None),
               GitHubOAuthState.expires_at > utcnow(), GitHubOAuthState.user_id == user.id)
        .values(used_at=utcnow()).returning(GitHubOAuthState.workspace_id)
    )).scalar_one_or_none()
    await db.commit()
    if workspace_id is None:
        raise CallbackFailed("invalid_state")

    def fail(reason: str) -> CallbackFailed:
        audit.record(db, "github.connect_failed", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                     target_type="workspace", target_id=workspace_id, details={"reason": reason})
        return CallbackFailed(reason, workspace_id)

    try:
        await workspace_access(db, user, workspace_id, "owner")  # still an owner now?
    except Exception:  # noqa: BLE001 - NotFound/Forbidden: membership changed since the flow started
        raise CallbackFailed("forbidden") from None
    if not code or not _CODE_RE.match(code) or not installation_id or not installation_id.isdigit() \
            or len(installation_id) > 19:
        exc = fail("invalid_request")
        await db.commit()
        raise exc

    provider = integration.selection.provider
    inst_id = int(installation_id)
    try:
        user_token = await asyncio.to_thread(provider.exchange_code, code)  # type: ignore[union-attr]
        try:
            accessible = await asyncio.to_thread(provider.user_installation_ids, user_token)  # type: ignore[union-attr]
        finally:
            await asyncio.to_thread(provider.revoke_user_token, user_token)  # type: ignore[union-attr]
        if inst_id not in accessible:
            exc = fail("installation_not_accessible")
            await db.commit()
            raise exc
        installation = await asyncio.to_thread(provider.get_installation, inst_id)  # type: ignore[union-attr]
    except CallbackFailed:
        raise
    except GitHubAuthError:
        exc = fail("authorization_failed")
        await db.commit()
        raise exc from None
    except GitHubError:
        exc = fail("github_unavailable")
        await db.commit()
        raise exc from None
    if installation.suspended:
        exc = fail("installation_suspended")
        await db.commit()
        raise exc

    existing = (await db.execute(select(GitHubConnection).where(
        GitHubConnection.workspace_id == workspace_id, GitHubConnection.installation_id == inst_id).with_for_update()
    )).scalar_one_or_none()
    values = {"account_login": installation.account_login[:100], "account_type": installation.account_type[:32],
              "account_id": installation.account_id, "repository_selection": installation.repository_selection[:16],
              "status": "active", "revoked_at": None, "simulated": integration.selection.simulated}
    if existing is None:
        connection = GitHubConnection(workspace_id=workspace_id, installation_id=inst_id, created_by=user.id, **values)
        db.add(connection)
        await db.flush()
    else:
        connection = existing
        for key, value in values.items():
            setattr(connection, key, value)
    audit.record(db, "github.connect", actor_id=user.id, ip=ip, workspace_id=workspace_id, target_type="github_connection",
                 target_id=connection.id, details={"installation_id": inst_id, "account": installation.account_login,
                                                   "reconnected": existing is not None,
                                                   "simulated": integration.selection.simulated})
    await db.commit()
    return workspace_id


async def list_connections(db: AsyncSession, user: User, workspace_id: uuid.UUID) -> list[GitHubConnection]:
    await workspace_access(db, user, workspace_id)
    return await repo.list_connections(db, workspace_id)


async def _connection(db: AsyncSession, user: User, workspace_id: uuid.UUID, connection_id: uuid.UUID,
                      minimum: str) -> GitHubConnection:
    await workspace_access(db, user, workspace_id, minimum)
    access = await repo.get_connection_for_user(db, user.id, workspace_id, connection_id)
    if access is None:
        raise NotFound("GitHub connection not found")
    return access.connection


async def disconnect(db: AsyncSession, user: User, workspace_id: uuid.UUID, connection_id: uuid.UUID, *,
                     integration: GitHubIntegration, ip: str | None) -> GitHubConnection:
    connection = await _connection(db, user, workspace_id, connection_id, "owner")
    if connection.status == "revoked":
        return connection  # idempotent
    if integration.tokens is not None:
        await integration.tokens.discard(db, connection)
    connection.status, connection.revoked_at = "revoked", utcnow()
    audit.record(db, "github.disconnect", actor_id=user.id, ip=ip, workspace_id=workspace_id,
                 target_type="github_connection", target_id=connection.id,
                 details={"installation_id": connection.installation_id})
    await db.commit()
    await db.refresh(connection)
    return connection


# --- repository discovery and linking ----------------------------------------------------------------

async def list_repositories(db: AsyncSession, user: User, workspace_id: uuid.UUID, connection_id: uuid.UUID, *,
                            page: int, per_page: int, integration: GitHubIntegration):
    _require_enabled(integration)
    connection = await _connection(db, user, workspace_id, connection_id, "editor")
    _rate_limit(integration, user)
    return await _with_token(db, integration, connection, integration.selection.provider.list_repositories,  # type: ignore[union-attr]
                             page=page, per_page=per_page)


async def get_project_repository(db: AsyncSession, user: User, project_id: uuid.UUID) -> ProjectRepository | None:
    await project_access(db, user, project_id)
    return await repo.get_project_repository(db, project_id)


async def link_repository(db: AsyncSession, user: User, project_id: uuid.UUID, *, connection_id: uuid.UUID,
                          repository_id: int, integration: GitHubIntegration, ip: str | None, replace: bool = False,
                          auto_ingest: bool | None = None) -> ProjectRepository:
    """Link (or refresh) the project's repository; with ``replace`` swap in a different one.

    Replacing soft-unlinks the current link (its snapshots stay as history) and is refused while that
    repository is being ingested. Without ``replace`` a different repository is refused (409).
    """
    _require_enabled(integration)
    access = await project_access(db, user, project_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot link a repository")
    connection = (await repo.get_connection_for_user(db, user.id, access.project.workspace_id, connection_id))
    if connection is None:
        # Connections of other workspaces are indistinguishable from missing ones.
        raise NotFound("GitHub connection not found")
    if connection.connection.status != "active":
        raise Conflict("This GitHub connection was disconnected; reconnect GitHub")

    def check_replace(existing: ProjectRepository | None) -> None:
        if existing is not None and existing.github_repository_id != repository_id and not replace:
            raise Conflict("This project already has a different repository linked; "
                           "unlink it first or relink with replace=true")

    check_replace(await repo.get_project_repository(db, project_id))
    _rate_limit(integration, user)
    # Proof of access: GitHub must return the repository for this installation's token.
    gh_repo = await _with_token(db, integration, connection.connection,
                                integration.selection.provider.get_repository, repository_id)  # type: ignore[union-attr]
    # Lock order project -> repository rows; re-read under the lock.
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    existing = await repo.get_project_repository(db, project_id, lock=True)
    check_replace(existing)
    replaced: ProjectRepository | None = None
    if existing is not None and existing.github_repository_id != gh_repo.id:
        if await repo.active_ingestion(db, existing.id):
            raise Conflict("The current repository is being ingested; wait for it to finish before relinking")
        existing.unlinked_at, existing.unlinked_by = utcnow(), user.id
        await db.flush()  # free the one-active-link slot before inserting the new link
        replaced, existing = existing, None
    target = existing or ProjectRepository(project_id=project_id, linked_by=user.id, github_repository_id=gh_repo.id)
    target.connection_id = connection.connection.id
    target.owner, target.name = gh_repo.owner[:100], gh_repo.name[:100]
    target.default_branch, target.private = gh_repo.default_branch[:255], gh_repo.private
    target.html_url, target.simulated = gh_repo.html_url[:500], integration.selection.simulated
    if auto_ingest is not None:
        target.auto_ingest = auto_ingest
    if existing is None:
        db.add(target)
    await db.flush()
    details: dict[str, Any] = {"repository": gh_repo.full_name, "repository_id": gh_repo.id,
                               "refreshed": existing is not None, "auto_ingest": target.auto_ingest}
    if replaced is not None:
        details["replaced"] = f"{replaced.owner}/{replaced.name}"
    audit.record(db, "repository.relink" if replaced is not None else "repository.link", actor_id=user.id, ip=ip,
                 workspace_id=access.project.workspace_id, target_type="project", target_id=project_id, details=details)
    await db.commit()
    await db.refresh(target)
    return target


async def unlink_repository(db: AsyncSession, user: User, project_id: uuid.UUID, *, ip: str | None) -> None:
    """Soft-unlink the active repository. Its snapshots stay readable as history; nothing is deleted."""
    access = await project_access(db, user, project_id, "editor")
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    linked = await repo.get_project_repository(db, project_id, lock=True)
    if linked is None:
        raise NotFound("No repository is linked to this project")
    if await repo.active_ingestion(db, linked.id):
        raise Conflict("The repository is being ingested; wait for it to finish before unlinking")
    linked.unlinked_at, linked.unlinked_by = utcnow(), user.id
    audit.record(db, "repository.unlink", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id,
                 details={"repository": f"{linked.owner}/{linked.name}", "repository_id": linked.github_repository_id})
    await db.commit()


async def update_repository(db: AsyncSession, user: User, project_id: uuid.UUID, *, auto_ingest: bool,
                            ip: str | None) -> ProjectRepository:
    access = await project_access(db, user, project_id, "editor")
    linked = await repo.get_project_repository(db, project_id, lock=True)
    if linked is None:
        raise NotFound("No repository is linked to this project")
    if auto_ingest and access.project.status != "active":
        raise Conflict("Archived projects cannot enable automatic ingestion")
    linked.auto_ingest = auto_ingest
    audit.record(db, "repository.update", actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="project", target_id=project_id, details={"auto_ingest": auto_ingest})
    await db.commit()
    await db.refresh(linked)
    return linked


# --- snapshots ---------------------------------------------------------------------------------------

async def request_snapshot(db: AsyncSession, user: User, project_id: uuid.UUID, *, branch: str | None,
                           integration: GitHubIntegration, settings: Settings, ip: str | None,
                           wake: Callable[[], None]) -> tuple[RepositorySnapshot, bool]:
    """Queue ingestion of the branch's current commit. Returns (snapshot, created_or_requeued).

    Idempotent per commit: an existing completed or in-progress snapshot of the same commit is returned;
    a failed one is re-queued.
    """
    _require_enabled(integration)
    access = await project_access(db, user, project_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot ingest repositories")
    linked = await repo.get_project_repository(db, project_id)
    if linked is None:
        raise Conflict("Link a GitHub repository to this project first")
    if linked.connection_id is None:
        raise Conflict("The GitHub connection for this repository was removed; reconnect GitHub")
    connection = await db.get(GitHubConnection, linked.connection_id)
    if connection is None or connection.status != "active":
        raise Conflict("The GitHub connection for this repository was disconnected; reconnect GitHub")
    limit = {"actions": (SNAPSHOT_REQUEST_ACTION,), "limit": settings.ingest_max_requests_per_hour,
             "window_seconds": 3600, "actor_id": user.id}
    if (wait := await attempt_limits.retry_after(db, **limit)) is not None:
        raise TooManyRequests("Too many snapshot requests. Try again later.", retry_after=wait)
    _rate_limit(integration, user)
    use_branch = branch or linked.default_branch
    sha = await _with_token(db, integration, connection, integration.selection.provider.resolve_branch,  # type: ignore[union-attr]
                            f"{linked.owner}/{linked.name}", use_branch)
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise UpstreamUnavailable("GitHub returned an unexpected commit id")

    # Serialise requests for this repository: one row per commit, at most one ingestion in progress.
    await db.execute(select(ProjectRepository.id).where(ProjectRepository.id == linked.id).with_for_update())
    same = (await db.execute(select(RepositorySnapshot).where(
        RepositorySnapshot.project_repository_id == linked.id, RepositorySnapshot.commit_sha == sha))).scalar_one_or_none()
    if same is not None and same.status in ("completed", "queued", "ingesting"):
        await db.commit()  # releases the lock; nothing was changed (a rollback would expire ``same``)
        return same, False
    busy = (await db.execute(select(RepositorySnapshot.id).where(
        RepositorySnapshot.project_repository_id == linked.id,
        RepositorySnapshot.status.in_(("queued", "ingesting"))).limit(1))).first()
    if busy is not None:
        raise Conflict("Another snapshot of this repository is being ingested; wait for it to finish")
    if same is not None:  # failed earlier: re-queue the same commit
        same.status, same.error, same.branch, same.requested_by = "queued", None, use_branch, user.id
        same.started_at = same.finished_at = None
        snapshot = same
    else:
        snapshot = RepositorySnapshot(project_repository_id=linked.id, branch=use_branch, commit_sha=sha,
                                      status="queued", simulated=integration.selection.simulated, requested_by=user.id)
        db.add(snapshot)
        await db.flush()
    audit.record(db, SNAPSHOT_REQUEST_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="repository_snapshot", target_id=snapshot.id,
                 details={"repository": f"{linked.owner}/{linked.name}", "branch": use_branch, "commit": sha})
    await db.commit()
    await db.refresh(snapshot)
    wake()
    return snapshot, True


async def list_snapshots(db: AsyncSession, user: User, project_id: uuid.UUID) -> list:
    """(snapshot, repository row) pairs for every repository ever linked to the project, newest first."""
    await project_access(db, user, project_id)
    return await repo.list_snapshots(db, project_id)


async def snapshot_access(db: AsyncSession, user: User, snapshot_id: uuid.UUID, minimum: str = "viewer",
                          *, lock: bool = False) -> SnapshotAccess:
    access = await repo.get_snapshot_for_user(db, user.id, snapshot_id, lock=lock)
    if access is None:
        raise NotFound(SNAPSHOT_NOT_FOUND)
    if ROLE_RANK[access.role] < ROLE_RANK[minimum]:
        raise Forbidden(f"This action requires the {minimum} role")
    return access


async def retry_snapshot(db: AsyncSession, user: User, snapshot_id: uuid.UUID, *, integration: GitHubIntegration,
                         settings: Settings, ip: str | None, wake: Callable[[], None]) -> SnapshotAccess:
    _require_enabled(integration)
    access = await snapshot_access(db, user, snapshot_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot ingest repositories")
    await db.execute(select(ProjectRepository.id).where(ProjectRepository.id == access.repository.id).with_for_update())
    access = await snapshot_access(db, user, snapshot_id, "editor", lock=True)
    if access.snapshot.status != "failed":
        raise Conflict(f"Only failed snapshots can be retried (status: {access.snapshot.status})")
    if access.repository.unlinked_at is not None:
        raise Conflict("This snapshot belongs to a repository that is no longer linked; request a new snapshot")
    connection = await db.get(GitHubConnection, access.repository.connection_id) if access.repository.connection_id else None
    if connection is None or connection.status != "active":
        raise Conflict("The GitHub connection for this repository was disconnected; reconnect GitHub")
    busy = (await db.execute(select(RepositorySnapshot.id).where(
        RepositorySnapshot.project_repository_id == access.repository.id,
        RepositorySnapshot.status.in_(("queued", "ingesting"))).limit(1))).first()
    if busy is not None:
        raise Conflict("Another snapshot of this repository is being ingested; wait for it to finish")
    limit = {"actions": (SNAPSHOT_REQUEST_ACTION,), "limit": settings.ingest_max_requests_per_hour,
             "window_seconds": 3600, "actor_id": user.id}
    if (wait := await attempt_limits.retry_after(db, **limit)) is not None:
        raise TooManyRequests("Too many snapshot requests. Try again later.", retry_after=wait)
    snap = access.snapshot
    snap.status, snap.error, snap.started_at, snap.finished_at, snap.requested_by = "queued", None, None, None, user.id
    audit.record(db, SNAPSHOT_REQUEST_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="repository_snapshot", target_id=snap.id, details={"retry": True, "commit": snap.commit_sha})
    await db.commit()
    wake()
    return await snapshot_access(db, user, snapshot_id)

