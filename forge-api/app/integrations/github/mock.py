"""Deterministic mock GitHub provider (``FORGE_GITHUB_PROVIDER=mock``). SIMULATED: never calls GitHub.

Lets the whole connect -> discover -> link -> ingest -> browse flow run locally and in tests without
credentials. Everything it returns is labelled simulated in the API and UI, and production refuses to
start with it. Its fixture repository deliberately contains files ingestion must filter out (``.env``, a
private key, ``node_modules``) so the filtering is visible.

The "authorization" round trip points back at ForgeOS's own callback with a mock code, exercising the
same state validation and installation verification as the real flow.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from app.integrations.github.base import (
    GitHubArchiveTooLarge,
    GitHubAuthError,
    GitHubNotFound,
    Installation,
    InstallationToken,
    Repository,
    RepositoryPage,
)

MOCK_INSTALLATION_ID = 424242
MOCK_ACCOUNT = "forgeos-demo"
MOCK_CODE_PREFIX = "mock-code-"
_UPDATED = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

SAMPLE_FILES: dict[str, bytes] = {
    "README.md": b"# Sample service\n\nA small service used to demonstrate ForgeOS repository ingestion.\n",
    "pyproject.toml": b'[project]\nname = "sample-service"\nversion = "0.1.0"\n',
    "src/sample_service/__init__.py": b'"""Sample service."""\n',
    "src/sample_service/app.py": b"def health() -> dict:\n    return {\"status\": \"ok\"}\n",
    "tests/test_app.py": b"from sample_service.app import health\n\n\ndef test_health():\n    assert health()[\"status\"] == \"ok\"\n",
    "docs/architecture.md": b"# Architecture\n\nOne module, one endpoint.\n",
    ".env.example": b"API_TOKEN=change-me\n",
    # Never indexed: secrets, dependency output.
    ".env": b"API_TOKEN=fake-mock-secret-value\n",
    "deploy/server.pem": b"-----BEGIN FAKE KEY-----\nnot-a-real-key\n-----END FAKE KEY-----\n",
    "node_modules/left-pad/index.js": b"module.exports = () => {};\n",
    "assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(32),
}

DEFAULT_REPOSITORIES = (
    Repository(id=9001, owner=MOCK_ACCOUNT, name="sample-service", default_branch="main", private=False,
               html_url=f"https://github.com/{MOCK_ACCOUNT}/sample-service", updated_at=_UPDATED),
    Repository(id=9002, owner=MOCK_ACCOUNT, name="internal-tools", default_branch="trunk", private=True,
               html_url=f"https://github.com/{MOCK_ACCOUNT}/internal-tools", updated_at=_UPDATED),
)


def build_tarball(files: Mapping[str, bytes], top: str, *, symlinks: Mapping[str, str] | None = None) -> bytes:
    """A gzip tarball shaped like GitHub's (one top-level directory)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        root = tarfile.TarInfo(top)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for path, data in sorted(files.items()):
            info = tarfile.TarInfo(f"{top}/{path}")
            info.size = len(data)
            info.mtime = int(_UPDATED.timestamp())
            tar.addfile(info, io.BytesIO(data))
        for path, target in (symlinks or {}).items():
            info = tarfile.TarInfo(f"{top}/{path}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


def commit_sha_for(files: Mapping[str, bytes], branch: str) -> str:
    digest = hashlib.sha1(branch.encode())  # noqa: S324 - deterministic fixture id, not security
    for path in sorted(files):
        digest.update(path.encode() + b"\0" + files[path])
    return digest.hexdigest()


class MockGitHubProvider:
    name = "mock"
    simulated = True

    def __init__(self, *, callback_url: str, repositories: tuple[Repository, ...] = DEFAULT_REPOSITORIES,
                 files: Mapping[str, Mapping[str, bytes]] | None = None,
                 tarball_override: Callable[[str, str], bytes] | None = None,
                 installation_ids: set[int] | None = None) -> None:
        self.callback_url = callback_url
        self.repositories = {r.id: r for r in repositories}
        self.files = {r.id: dict((files or {}).get(r.full_name, SAMPLE_FILES)) for r in repositories}
        self.tarball_override = tarball_override
        self.installation_ids = {MOCK_INSTALLATION_ID} if installation_ids is None else installation_ids
        #: Test hooks: set to an exception instance to make the next matching call fail.
        self.fail: dict[str, Exception] = {}
        #: Like ``fail`` but raised once, then removed.
        self.fail_once: dict[str, Exception] = {}
        self.revoked_tokens: list[str] = []
        self.calls: list[str] = []

    def _maybe_fail(self, op: str) -> None:
        self.calls.append(op)
        if op in self.fail_once:
            raise self.fail_once.pop(op)
        if op in self.fail:
            raise self.fail[op]

    # -- connection -------------------------------------------------------------------------------------

    def authorize_url(self, state: str) -> str:
        query = urlencode({"code": f"{MOCK_CODE_PREFIX}{state[:8]}", "installation_id": MOCK_INSTALLATION_ID,
                           "setup_action": "install", "state": state})
        return f"{self.callback_url}?{query}"

    def exchange_code(self, code: str) -> str:
        self._maybe_fail("exchange_code")
        if not code.startswith(MOCK_CODE_PREFIX):
            raise GitHubAuthError("GitHub did not accept the authorization code")
        return f"mock-user-token-{code[len(MOCK_CODE_PREFIX):]}"

    def user_installation_ids(self, user_token: str) -> set[int]:
        self._maybe_fail("user_installation_ids")
        return set(self.installation_ids)

    def revoke_user_token(self, user_token: str) -> None:
        self.revoked_tokens.append("user")

    # -- app-level --------------------------------------------------------------------------------------

    def get_installation(self, installation_id: int) -> Installation:
        self._maybe_fail("get_installation")
        if installation_id not in self.installation_ids:
            raise GitHubNotFound("Not found on GitHub, or not accessible to this installation")
        return Installation(id=installation_id, account_login=MOCK_ACCOUNT, account_type="Organization",
                            account_id=777, repository_selection="selected", suspended=False)

    def create_installation_token(self, installation_id: int) -> InstallationToken:
        self._maybe_fail("create_installation_token")
        if installation_id not in self.installation_ids:
            raise GitHubAuthError("GitHub refused the request (credentials revoked, expired or lacking access)")
        return InstallationToken(token=f"mock-installation-token-{installation_id}",
                                 expires_at=datetime.now(UTC) + timedelta(hours=1))

    def revoke_installation_token(self, token: str) -> None:
        self.revoked_tokens.append("installation")

    # -- repositories -----------------------------------------------------------------------------------

    def list_repositories(self, token: str, *, page: int, per_page: int) -> RepositoryPage:
        self._maybe_fail("list_repositories")
        repos = sorted(self.repositories.values(), key=lambda r: r.full_name)
        start = (page - 1) * per_page
        return RepositoryPage(repositories=repos[start:start + per_page], has_more=start + per_page < len(repos),
                              total_count=len(repos))

    def get_repository(self, token: str, repository_id: int) -> Repository:
        self._maybe_fail("get_repository")
        repo = self.repositories.get(repository_id)
        if repo is None:
            raise GitHubNotFound("Not found on GitHub, or not accessible to this installation")
        return repo

    def _repo_by_name(self, full_name: str) -> Repository:
        repo = next((r for r in self.repositories.values() if r.full_name == full_name), None)
        if repo is None:
            raise GitHubNotFound("Not found on GitHub, or not accessible to this installation")
        return repo

    def resolve_branch(self, token: str, full_name: str, branch: str) -> str:
        self._maybe_fail("resolve_branch")
        repo = self._repo_by_name(full_name)
        if branch not in (repo.default_branch, "develop"):
            raise GitHubNotFound("Not found on GitHub, or not accessible to this installation")
        return commit_sha_for(self.files[repo.id], branch)

    def download_tarball(self, token: str, full_name: str, commit_sha: str, *, max_bytes: int) -> bytes:
        self._maybe_fail("download_tarball")
        repo = self._repo_by_name(full_name)
        data = (self.tarball_override(full_name, commit_sha) if self.tarball_override
                else build_tarball(self.files[repo.id], f"{repo.owner}-{repo.name}-{commit_sha[:7]}"))
        if len(data) > max_bytes:
            raise GitHubArchiveTooLarge(f"Repository archive exceeds {max_bytes} bytes")
        return data
