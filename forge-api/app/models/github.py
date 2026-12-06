"""GitHub connections, project repositories and ingested repository snapshots.

Ownership: a connection belongs to a workspace; a linked repository belongs to a project (one per
project); snapshots belong to the linked repository; files belong to a snapshot. Every API query reaches
these rows through workspace membership (see app/repositories/github.py).

Deleting a project or workspace cascades to its rows. Disconnecting GitHub only marks the connection
``revoked`` (and deletes its cached credential), so stored snapshots remain readable history.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

SNAPSHOT_STATUSES = ("queued", "ingesting", "completed", "failed")
CONTENT_STATUSES = ("stored", "binary", "too_large")


class GitHubOAuthState(Base):
    """Single-use, short-lived state for one connection attempt. Only a SHA-256 hash of the state is stored."""

    __tablename__ = "github_oauth_states"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GitHubConnection(Base):
    """A GitHub App installation connected to a workspace."""

    __tablename__ = "github_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "installation_id", name="uq_github_connections_workspace_installation"),
        CheckConstraint("status IN ('active', 'revoked')", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    installation_id: Mapped[int] = mapped_column(BigInteger, index=True)
    account_login: Mapped[str] = mapped_column(String(100))
    account_type: Mapped[str] = mapped_column(String(32))
    account_id: Mapped[int] = mapped_column(BigInteger)
    repository_selection: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    #: True when created through the mock provider (never real GitHub data).
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GitHubInstallationToken(Base):
    """Cached installation access token, AES-256-GCM encrypted (app/security/credentials.py). Never plaintext."""

    __tablename__ = "github_installation_tokens"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("github_connections.id", ondelete="CASCADE"), primary_key=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    key_id: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ProjectRepository(Base):
    """A GitHub repository linked to a project, verified accessible when linked.

    At most one *active* link per project (``unlinked_at IS NULL``, partial unique index). Unlinking or
    relinking keeps the old row (``unlinked_at`` set) so its snapshots remain as history.
    """

    __tablename__ = "project_repositories"
    __table_args__ = (
        Index("ux_project_repositories_active_project", "project_id", unique=True,
              postgresql_where=text("unlinked_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("github_connections.id", ondelete="SET NULL"), index=True)
    github_repository_id: Mapped[int] = mapped_column(BigInteger)
    owner: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(100))
    default_branch: Mapped[str] = mapped_column(String(255))
    private: Mapped[bool] = mapped_column(Boolean)
    html_url: Mapped[str] = mapped_column(String(500))
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    linked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    #: Queue a snapshot automatically on push to the default branch (signed webhook). Opt-in.
    auto_ingest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    unlinked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unlinked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RepositorySnapshot(Base):
    """One ingestion of a repository at an exact commit. The row is also the ingestion job (status, attempts)."""

    __tablename__ = "repository_snapshots"
    __table_args__ = (
        UniqueConstraint("project_repository_id", "commit_sha", name="uq_repository_snapshots_repo_commit"),
        CheckConstraint("status IN ('queued', 'ingesting', 'completed', 'failed')", name="status_valid"),
        CheckConstraint("commit_sha ~ '^[0-9a-f]{40}$'", name="commit_sha_valid"),
        Index("ix_repository_snapshots_repo_created_at", "project_repository_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_repositories.id", ondelete="CASCADE"), index=True)
    branch: Mapped[str] = mapped_column(String(255))
    commit_sha: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    file_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    stored_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    archive_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    #: Entries not indexed, by reason (excluded_dir, secret, symlink, ...).
    skipped: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SnapshotFile(Base):
    """One indexed file. ``content`` holds UTF-8 text only (binary/oversized files keep metadata and hash)."""

    __tablename__ = "snapshot_files"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "path", name="uq_snapshot_files_snapshot_path"),
        CheckConstraint("content_status IN ('stored', 'binary', 'too_large')", name="content_status_valid"),
        # Directory listing: exact match on (snapshot, parent), ordered/paged by path. Collation-independent.
        Index("ix_snapshot_files_snapshot_parent_path", "snapshot_id", "parent", "path"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    #: Directory containing the file ("" = repository root).
    parent: Mapped[str] = mapped_column(String(1024), default="", server_default="")
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    content_status: Mapped[str] = mapped_column(String(16))
    content: Mapped[str | None] = mapped_column(Text)


class SnapshotDirectory(Base):
    """Every directory of a snapshot (derived from file paths at ingestion), for paginated tree listing."""

    __tablename__ = "snapshot_directories"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "path", name="uq_snapshot_directories_snapshot_path"),
        Index("ix_snapshot_directories_snapshot_parent_path", "snapshot_id", "parent", "path"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    parent: Mapped[str] = mapped_column(String(1024))


class GitHubWebhookDelivery(Base):
    """One received webhook delivery (``X-GitHub-Delivery``). The unique id makes processing idempotent and
    rejects replays of an already-processed delivery."""

    __tablename__ = "github_webhook_deliveries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    delivery_id: Mapped[str] = mapped_column(String(64), unique=True)
    event: Mapped[str] = mapped_column(String(64))
    action: Mapped[str | None] = mapped_column(String(64))
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    repository_id: Mapped[int | None] = mapped_column(BigInteger)
    #: What processing did (e.g. queued:2, ignored_branch, revoked:1). No payload is stored.
    outcome: Mapped[str] = mapped_column(String(64), default="received", server_default="received")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
