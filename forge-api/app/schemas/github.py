"""GitHub integration and repository snapshot DTOs. No schema here carries a token or credential."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from app.schemas.common import InputModel, OutputModel

_BRANCH_CHARS = re.compile(r"^[A-Za-z0-9._/-]{1,255}$")


def _check_branch(value: str) -> str:
    """Conservative subset of git ref names: no "..", "//", leading "-"/"/", trailing "/" or ".lock"."""
    if (not _BRANCH_CHARS.match(value) or ".." in value or "//" in value or value.startswith(("-", "/"))
            or value.endswith(("/", ".lock", "."))):
        raise ValueError("not an acceptable branch name")
    return value


Branch = Annotated[str, AfterValidator(_check_branch)]


class GitHubStatusOut(OutputModel):
    #: disabled | mock | app
    mode: str
    enabled: bool
    simulated: bool
    reason: str | None
    #: Repository permissions ForgeOS requests (always read-only).
    permissions: dict[str, str]
    limits: dict[str, int]
    #: Origin the browser may be sent to for authorization (GitHub.com or a GitHub Enterprise Server); null in mock mode.
    authorize_origin: str | None
    webhooks_enabled: bool


class ConnectStartOut(OutputModel):
    #: Where the browser should go next (GitHub's installation page, or the mock callback).
    authorize_url: str
    expires_at: datetime


class ConnectionOut(OutputModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    installation_id: int
    account_login: str
    account_type: str
    repository_selection: str
    status: str
    simulated: bool
    created_at: datetime
    revoked_at: datetime | None


class RepositoryOut(OutputModel):
    id: int
    owner: str
    name: str
    full_name: str
    default_branch: str
    private: bool
    html_url: str
    updated_at: datetime | None
    archived: bool


class RepositoryPageOut(OutputModel):
    repositories: list[RepositoryOut]
    page: int
    per_page: int
    has_more: bool
    total_count: int


class LinkRepositoryIn(InputModel):
    connection_id: uuid.UUID
    #: GitHub's numeric repository id, as listed for this connection (re-verified with GitHub on link).
    repository_id: Annotated[int, Field(gt=0, lt=2**63)]
    #: Required to swap in a different repository; the current link is kept as history.
    replace: bool = False
    #: Queue a snapshot on pushes to the default branch (signed webhooks). Unchanged when omitted.
    auto_ingest: bool | None = None


class RepositoryUpdateIn(InputModel):
    auto_ingest: bool


class ProjectRepositoryOut(OutputModel):
    id: uuid.UUID
    project_id: uuid.UUID
    connection_id: uuid.UUID | None
    connection_status: str | None
    github_repository_id: int
    owner: str
    name: str
    full_name: str
    default_branch: str
    private: bool
    html_url: str
    simulated: bool
    auto_ingest: bool
    created_at: datetime


class SnapshotRequestIn(InputModel):
    #: Defaults to the repository's default branch.
    branch: Branch | None = None


class SnapshotOut(OutputModel):
    id: uuid.UUID
    project_id: uuid.UUID
    repository_full_name: str
    #: False for snapshots of a repository that was since unlinked or replaced (kept as history).
    repository_active: bool
    #: Null when queued by a push webhook.
    requested_by: uuid.UUID | None
    branch: str
    commit_sha: str
    status: Literal["queued", "ingesting", "completed", "failed"]
    error: str | None
    attempts: int
    file_count: int
    stored_bytes: int
    archive_bytes: int
    skipped: dict[str, int]
    simulated: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class SnapshotFileOut(OutputModel):
    path: str
    size: int
    sha256: str
    content_status: Literal["stored", "binary", "too_large"]


class TreeOut(OutputModel):
    path: str
    directories: list[str]
    files: list[SnapshotFileOut]
    #: Pass as ``after`` to get the next page; null on the last page.
    next_after: str | None


class FileContentOut(SnapshotFileOut):
    #: UTF-8 text; null when the file is binary or over the size limit.
    content: str | None
