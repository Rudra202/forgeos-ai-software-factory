"""GitHub App webhooks: signed, idempotent, queue-only.

Trust and safety:
* Disabled unless ``FORGE_GITHUB_WEBHOOK_SECRET`` is set (and GitHub is enabled): the endpoint is 404.
* The body is read with a size cap, then authenticated with ``X-Hub-Signature-256`` (HMAC-SHA256 of the raw
  body with the shared secret, constant-time comparison) **before** it is parsed. No session or cookie is
  involved, which is why this one path is exempt from the browser CSRF check.
* Each ``X-GitHub-Delivery`` id is recorded in ``github_webhook_deliveries`` in the same transaction as its
  processing: a repeated or replayed delivery is acknowledged and ignored, and a processing failure rolls
  back so GitHub's redelivery is processed cleanly. No payload content is stored.
* Pushes never ingest synchronously: they only *queue* a snapshot (the worker does the rest), and only for
  links that opted in (``auto_ingest``), on the repository's default branch, whose repository id **and**
  installation id match an active connection of an active project. The download is then authorized by the
  installation token as usual, so GitHub itself still enforces access.
* ``installation`` deleted/suspend events revoke the matching connections (and delete cached tokens).
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    GitHubConnection,
    GitHubInstallationToken,
    GitHubWebhookDelivery,
    Project,
    ProjectRepository,
    RepositorySnapshot,
)
from app.models.base import utcnow
from app.services import audit

DELIVERY_RE = re.compile(r"^[0-9A-Za-z-]{8,64}$")
EVENT_RE = re.compile(r"^[a-z_]{1,64}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
NULL_SHA = "0" * 40


class WebhookRejected(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip().lower())


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


async def handle(db: AsyncSession, *, event: str, delivery_id: str, payload: dict[str, Any],
                 simulated: bool, wake: Callable[[], None]) -> tuple[bool, str]:
    """Record and process one authenticated delivery. Returns (processed, outcome)."""
    installation_id = _int((payload.get("installation") or {}).get("id")) if isinstance(payload.get("installation"), dict) else None
    repository_id = _int((payload.get("repository") or {}).get("id")) if isinstance(payload.get("repository"), dict) else None
    action = payload.get("action") if isinstance(payload.get("action"), str) else None
    inserted = (await db.execute(
        insert(GitHubWebhookDelivery).values(delivery_id=delivery_id, event=event, action=(action or None) and action[:64],
                                             installation_id=installation_id, repository_id=repository_id)
        .on_conflict_do_nothing(index_elements=[GitHubWebhookDelivery.delivery_id])
        .returning(GitHubWebhookDelivery.id)
    )).scalar_one_or_none()
    if inserted is None:
        await db.rollback()
        return False, "duplicate"

    queued = 0
    if event == "ping":
        outcome = "pong"
    elif event == "push":
        outcome, queued = await _push(db, payload, installation_id, repository_id, delivery_id, simulated)
    elif event == "installation" and action in ("deleted", "suspend"):
        outcome = await _revoke_installation(db, installation_id, action)
    else:
        outcome = "ignored_event"
    await db.execute(update(GitHubWebhookDelivery).where(GitHubWebhookDelivery.id == inserted).values(outcome=outcome[:64]))
    await db.commit()
    if queued:
        wake()
    return True, outcome


async def _push(db: AsyncSession, payload: dict[str, Any], installation_id: int | None, repository_id: int | None,
                delivery_id: str, simulated: bool) -> tuple[str, int]:
    ref, after = payload.get("ref"), payload.get("after")
    if payload.get("deleted") is True or after == NULL_SHA:
        return "ignored_deleted_ref", 0
    if not installation_id or not repository_id or not isinstance(ref, str) or not isinstance(after, str) \
            or not SHA_RE.match(after) or not ref.startswith("refs/heads/"):
        return "ignored_invalid_payload", 0
    branch = ref[len("refs/heads/"):]
    links = (await db.execute(
        select(ProjectRepository, Project.workspace_id)
        .join(GitHubConnection, GitHubConnection.id == ProjectRepository.connection_id)
        .join(Project, Project.id == ProjectRepository.project_id)
        .where(ProjectRepository.github_repository_id == repository_id, ProjectRepository.unlinked_at.is_(None),
               ProjectRepository.auto_ingest.is_(True), GitHubConnection.installation_id == installation_id,
               GitHubConnection.status == "active", Project.status == "active")
        .order_by(ProjectRepository.id)
        .with_for_update(of=ProjectRepository)
    )).all()
    if not links:
        return "no_matching_link", 0
    queued = skipped = 0
    for link, workspace_id in links:
        if branch != link.default_branch:
            skipped += 1
            continue
        exists = (await db.execute(select(RepositorySnapshot.id).where(
            RepositorySnapshot.project_repository_id == link.id, RepositorySnapshot.commit_sha == after))).first()
        busy = (await db.execute(select(RepositorySnapshot.id).where(
            RepositorySnapshot.project_repository_id == link.id,
            RepositorySnapshot.status.in_(("queued", "ingesting"))).limit(1))).first()
        if exists or busy:
            skipped += 1
            continue
        snapshot = RepositorySnapshot(project_repository_id=link.id, branch=branch, commit_sha=after, status="queued",
                                      simulated=link.simulated or simulated, requested_by=None)
        db.add(snapshot)
        await db.flush()
        audit.record(db, "repository.snapshot_webhook", actor_id=None, ip=None, workspace_id=workspace_id,
                     target_type="repository_snapshot", target_id=snapshot.id,
                     details={"repository": f"{link.owner}/{link.name}", "commit": after, "delivery": delivery_id})
        queued += 1
    return (f"queued:{queued}" if queued else f"skipped:{skipped}"), queued


async def _revoke_installation(db: AsyncSession, installation_id: int | None, action: str) -> str:
    if not installation_id:
        return "ignored_invalid_payload"
    revoked = (await db.execute(
        update(GitHubConnection)
        .where(GitHubConnection.installation_id == installation_id, GitHubConnection.status == "active")
        .values(status="revoked", revoked_at=utcnow())
        .returning(GitHubConnection.id, GitHubConnection.workspace_id)
    )).all()
    for connection_id, workspace_id in revoked:
        await db.execute(delete(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection_id))
        audit.record(db, "github.installation_revoked", actor_id=None, ip=None, workspace_id=workspace_id,
                     target_type="github_connection", target_id=connection_id,
                     details={"installation_id": installation_id, "reason": action})
    return f"revoked:{len(revoked)}"
