"""GitHub provider port: the only code that talks to GitHub implements this.

Least privilege: ForgeOS uses a GitHub App with **Contents: read** and **Metadata: read** repository
permissions only, and asks for exactly those when it mints an installation token. Nothing here can write
to GitHub.

Errors are typed and carry generic, token-free messages; services map them to HTTP responses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

#: Repository permissions requested for every installation token (never more).
READ_ONLY_PERMISSIONS = {"contents": "read", "metadata": "read"}


class GitHubError(Exception):
    """Base error. ``str(exc)`` is safe to show (never contains tokens or response bodies)."""

    status = 502

    def __init__(self, message: str = "", *, http_status: int | None = None) -> None:
        super().__init__(message)
        #: GitHub's HTTP status, when the error came from a response (e.g. 401 vs 403).
        self.http_status = http_status


class GitHubAuthError(GitHubError):
    """Credentials rejected, revoked or lacking access (401/403 from GitHub, or a bad OAuth code)."""

    status = 403


class GitHubNotFound(GitHubError):
    status = 404


class GitHubRateLimited(GitHubError):
    status = 429

    def __init__(self, message: str, retry_after: int = 60, *, http_status: int | None = None) -> None:
        super().__init__(message, http_status=http_status)
        self.retry_after = retry_after


class GitHubUnavailable(GitHubError):
    status = 503


class GitHubArchiveTooLarge(GitHubError):
    status = 413


@dataclass(frozen=True)
class Installation:
    id: int
    account_login: str
    account_type: str
    account_id: int
    repository_selection: str
    suspended: bool


@dataclass(frozen=True)
class Repository:
    id: int
    owner: str
    name: str
    default_branch: str
    private: bool
    html_url: str
    updated_at: datetime | None
    archived: bool = False

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: datetime

    def __repr__(self) -> str:
        return f"InstallationToken(token=***, expires_at={self.expires_at.isoformat()})"


@dataclass(frozen=True)
class RepositoryPage:
    repositories: list[Repository]
    has_more: bool
    total_count: int


class GitHubProvider(Protocol):
    name: str
    simulated: bool

    # -- connection (user authorization proves which installations the person can access) -----------
    def authorize_url(self, state: str) -> str: ...

    def exchange_code(self, code: str) -> str:
        """Exchange the callback's OAuth code for a short-lived user token (never stored)."""
        ...

    def user_installation_ids(self, user_token: str) -> set[int]: ...

    def revoke_user_token(self, user_token: str) -> None: ...

    # -- app-level (authenticated as the GitHub App) ---------------------------------------------------
    def get_installation(self, installation_id: int) -> Installation: ...

    def create_installation_token(self, installation_id: int) -> InstallationToken: ...

    def revoke_installation_token(self, token: str) -> None: ...

    # -- repository access (installation token) ---------------------------------------------------------
    def list_repositories(self, token: str, *, page: int, per_page: int) -> RepositoryPage: ...

    def get_repository(self, token: str, repository_id: int) -> Repository: ...

    def resolve_branch(self, token: str, full_name: str, branch: str) -> str:
        """Commit SHA at the tip of ``branch``."""
        ...

    def download_tarball(self, token: str, full_name: str, commit_sha: str, *, max_bytes: int) -> bytes:
        """The repository tarball (gzip) at exactly ``commit_sha``; raises ``GitHubArchiveTooLarge`` past ``max_bytes``."""
        ...
