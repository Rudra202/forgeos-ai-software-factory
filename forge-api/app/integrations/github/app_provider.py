"""Real GitHub App provider (REST API v3 via ``httpx2``).

**Not verified against live GitHub** in this repository's test suite (no App credentials are available);
request shapes, JWT signing, error mapping, pagination, redirect and size handling are tested against a
mocked transport. See docs/github-integration.md for the setup needed to verify it live.

Security properties:
* App JWTs are RS256, valid ~9 minutes (GitHub's maximum is 10), with ``iat`` backdated 60 s for clock skew.
* Installation tokens are requested with ``READ_ONLY_PERMISSIONS`` explicitly, so even an App configured
  with broader permissions hands ForgeOS a read-only token.
* Tokens are sent only to the configured GitHub API host. Tarball downloads follow GitHub's redirect
  manually: the target must be a GitHub host, and the Authorization header is not forwarded.
* Error messages are generic; response bodies and tokens are never included or logged.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, datetime
from urllib.parse import quote, urlencode, urlsplit

import httpx2
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.integrations.github.base import (
    READ_ONLY_PERMISSIONS,
    GitHubArchiveTooLarge,
    GitHubAuthError,
    GitHubError,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubUnavailable,
    Installation,
    InstallationToken,
    Repository,
    RepositoryPage,
)

API_VERSION = "2022-11-28"
USER_AGENT = "ForgeOS-GitHub-App"
MAX_INSTALLATION_PAGES = 10


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _repository(data: dict) -> Repository:
    try:
        return Repository(
            id=int(data["id"]), owner=str(data["owner"]["login"]), name=str(data["name"]),
            default_branch=str(data.get("default_branch") or "main"), private=bool(data.get("private")),
            html_url=str(data.get("html_url") or ""), updated_at=_parse_time(data.get("pushed_at") or data.get("updated_at")),
            archived=bool(data.get("archived")),
        )
    except (KeyError, TypeError, ValueError):
        raise GitHubUnavailable("GitHub returned an unexpected repository format") from None


class GitHubAppProvider:
    name = "github_app"
    simulated = False

    def __init__(self, *, app_id: str, app_slug: str, client_id: str, client_secret: str, private_key_pem: str,
                 callback_url: str, api_url: str = "https://api.github.com", web_url: str = "https://github.com",
                 timeout_s: float = 30.0, transport: httpx2.BaseTransport | None = None,
                 clock=time.time) -> None:
        try:
            key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
        except (ValueError, TypeError):
            raise GitHubError("GitHub App private key is not a valid unencrypted PEM key") from None
        if not isinstance(key, rsa.RSAPrivateKey):
            raise GitHubError("GitHub App private key must be an RSA key")
        self._key = key
        self.app_id, self.app_slug, self.client_id = app_id, app_slug, client_id
        self._client_secret = client_secret
        self.callback_url = callback_url
        self.api_url, self.web_url = api_url.rstrip("/"), web_url.rstrip("/")
        self._clock = clock
        common = {"timeout": timeout_s, "transport": transport, "follow_redirects": False,
                  "headers": {"User-Agent": USER_AGENT, "X-GitHub-Api-Version": API_VERSION}}
        self._api = httpx2.Client(base_url=self.api_url, **common)
        self._web = httpx2.Client(base_url=self.web_url, **common)
        self._download = httpx2.Client(**common)
        api_host = urlsplit(self.api_url).hostname or ""
        web_host = urlsplit(self.web_url).hostname or ""
        #: Hosts a tarball redirect may point to, derived from the configured GitHub: codeload.github.com for
        #: GitHub.com; the server's own host (e.g. /_codeload) for GitHub Enterprise Server. Nothing hardcoded.
        self._download_hosts = {api_host, web_host, f"codeload.{web_host}"}

    def __repr__(self) -> str:
        return f"GitHubAppProvider(app_id={self.app_id!r}, api_url={self.api_url!r})"

    # -- authentication helpers ---------------------------------------------------------------------

    def app_jwt(self) -> str:
        now = int(self._clock())
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
        payload = _b64url(json.dumps({"iat": now - 60, "exp": now + 540, "iss": self.app_id},
                                     separators=(",", ":")).encode())
        signing_input = f"{header}.{payload}".encode("ascii")
        signature = self._key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        return f"{header}.{payload}.{_b64url(signature)}"

    @staticmethod
    def _bearer(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}

    def _send(self, client: httpx2.Client, method: str, url: str, **kwargs) -> httpx2.Response:
        try:
            response = client.request(method, url, **kwargs)
        except httpx2.TimeoutException:
            raise GitHubUnavailable("GitHub did not respond in time") from None
        except httpx2.HTTPError:
            raise GitHubUnavailable("Could not reach GitHub") from None
        self._raise_for_status(response)
        return response

    @staticmethod
    def _raise_for_status(response: httpx2.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        # Primary limits: 403/429 with x-ratelimit-remaining: 0. Secondary limits: 403/429 with retry-after while
        # remaining > 0. Neither is an authorization failure (which would revoke the connection).
        if status == 429 or (status == 403 and (response.headers.get("x-ratelimit-remaining") == "0"
                                                or response.headers.get("retry-after"))):
            retry_after = response.headers.get("retry-after")
            reset = response.headers.get("x-ratelimit-reset")
            wait = 60
            if retry_after and retry_after.isdigit():
                wait = int(retry_after)
            elif reset and reset.isdigit():
                wait = max(1, int(reset) - int(time.time()))
            raise GitHubRateLimited("GitHub rate limit reached", retry_after=min(wait, 3600), http_status=status)
        if status in (401, 403):
            raise GitHubAuthError("GitHub refused the request (credentials revoked, expired or lacking access)",
                                  http_status=status)
        if status == 404:
            raise GitHubNotFound("Not found on GitHub, or not accessible to this installation", http_status=status)
        if status >= 500:
            raise GitHubUnavailable("GitHub is unavailable", http_status=status)
        raise GitHubError(f"GitHub rejected the request (HTTP {status})", http_status=status)

    @staticmethod
    def _json(response: httpx2.Response) -> dict:
        try:
            data = response.json()
        except ValueError:
            raise GitHubUnavailable("GitHub returned an invalid response") from None
        if not isinstance(data, dict):
            raise GitHubUnavailable("GitHub returned an unexpected response")
        return data

    # -- connection -------------------------------------------------------------------------------------

    def authorize_url(self, state: str) -> str:
        # Installing the App with "Request user authorization (OAuth) during installation" enabled returns
        # both installation_id and an OAuth code to the callback; the code lets us verify the installation.
        return f"{self.web_url}/apps/{quote(self.app_slug)}/installations/new?{urlencode({'state': state})}"

    def exchange_code(self, code: str) -> str:
        response = self._send(self._web, "POST", "/login/oauth/access_token", headers={"Accept": "application/json"},
                              data={"client_id": self.client_id, "client_secret": self._client_secret, "code": code,
                                    "redirect_uri": self.callback_url})
        token = self._json(response).get("access_token")
        if not isinstance(token, str) or not token:
            raise GitHubAuthError("GitHub did not accept the authorization code")
        return token

    def user_installation_ids(self, user_token: str) -> set[int]:
        ids: set[int] = set()
        for page in range(1, MAX_INSTALLATION_PAGES + 1):
            data = self._json(self._send(self._api, "GET", "/user/installations", headers=self._bearer(user_token),
                                         params={"per_page": 100, "page": page}))
            batch = data.get("installations") or []
            ids.update(int(i["id"]) for i in batch if isinstance(i, dict) and "id" in i)
            if len(batch) < 100:
                break
        return ids

    def revoke_user_token(self, user_token: str) -> None:
        try:
            self._send(self._api, "DELETE", f"/applications/{quote(self.client_id)}/token",
                       auth=(self.client_id, self._client_secret), json={"access_token": user_token},
                       headers={"Accept": "application/vnd.github+json"})
        except GitHubError:
            pass  # best effort: the token is short-lived and never stored

    # -- app-level --------------------------------------------------------------------------------------

    def get_installation(self, installation_id: int) -> Installation:
        data = self._json(self._send(self._api, "GET", f"/app/installations/{int(installation_id)}",
                                     headers=self._bearer(self.app_jwt())))
        try:
            account = data["account"]
            return Installation(id=int(data["id"]), account_login=str(account["login"]),
                                account_type=str(account.get("type") or "User"), account_id=int(account["id"]),
                                repository_selection=str(data.get("repository_selection") or "selected"),
                                suspended=data.get("suspended_at") is not None)
        except (KeyError, TypeError, ValueError):
            raise GitHubUnavailable("GitHub returned an unexpected installation format") from None

    def create_installation_token(self, installation_id: int) -> InstallationToken:
        data = self._json(self._send(self._api, "POST", f"/app/installations/{int(installation_id)}/access_tokens",
                                     headers=self._bearer(self.app_jwt()), json={"permissions": READ_ONLY_PERMISSIONS}))
        token, expires = data.get("token"), _parse_time(data.get("expires_at"))
        if not isinstance(token, str) or not token or expires is None:
            raise GitHubUnavailable("GitHub returned an unexpected token response")
        return InstallationToken(token=token, expires_at=expires)

    def revoke_installation_token(self, token: str) -> None:
        try:
            self._send(self._api, "DELETE", "/installation/token", headers=self._bearer(token))
        except GitHubError:
            pass  # best effort: installation tokens expire within an hour anyway

    # -- repositories -----------------------------------------------------------------------------------

    def list_repositories(self, token: str, *, page: int, per_page: int) -> RepositoryPage:
        data = self._json(self._send(self._api, "GET", "/installation/repositories", headers=self._bearer(token),
                                     params={"page": page, "per_page": per_page}))
        repos = [_repository(r) for r in (data.get("repositories") or []) if isinstance(r, dict)]
        total = int(data.get("total_count") or 0)
        return RepositoryPage(repositories=repos, has_more=page * per_page < total, total_count=total)

    def get_repository(self, token: str, repository_id: int) -> Repository:
        return _repository(self._json(self._send(self._api, "GET", f"/repositories/{int(repository_id)}",
                                                 headers=self._bearer(token))))

    def resolve_branch(self, token: str, full_name: str, branch: str) -> str:
        data = self._json(self._send(self._api, "GET", f"/repos/{quote(full_name, safe='/')}/branches/{quote(branch, safe='')}",
                                     headers=self._bearer(token)))
        sha = (data.get("commit") or {}).get("sha") if isinstance(data.get("commit"), dict) else None
        if not isinstance(sha, str) or len(sha) != 40:
            raise GitHubUnavailable("GitHub returned an unexpected branch format")
        return sha

    def download_tarball(self, token: str, full_name: str, commit_sha: str, *, max_bytes: int) -> bytes:
        response = self._send(self._api, "GET", f"/repos/{quote(full_name, safe='/')}/tarball/{quote(commit_sha, safe='')}",
                              headers=self._bearer(token))
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("location", "")
            target = urlsplit(location)
            if target.scheme != "https" and urlsplit(self.api_url).scheme == "https":
                raise GitHubUnavailable("GitHub redirected the download to a non-HTTPS location")
            if target.hostname not in self._download_hosts:
                raise GitHubUnavailable("GitHub redirected the download to an unexpected host")
            return self._read_capped(self._download, location, max_bytes)  # no Authorization header
        return self._cap(response.content, max_bytes)

    def _read_capped(self, client: httpx2.Client, url: str, max_bytes: int) -> bytes:
        try:
            with client.stream("GET", url) as response:
                self._raise_for_status(response)
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise GitHubArchiveTooLarge(f"Repository archive exceeds {max_bytes} bytes")
                chunks, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise GitHubArchiveTooLarge(f"Repository archive exceeds {max_bytes} bytes")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx2.TimeoutException:
            raise GitHubUnavailable("GitHub did not respond in time") from None
        except httpx2.HTTPError:
            raise GitHubUnavailable("Could not download the repository archive") from None

    @staticmethod
    def _cap(content: bytes, max_bytes: int) -> bytes:
        if len(content) > max_bytes:
            raise GitHubArchiveTooLarge(f"Repository archive exceeds {max_bytes} bytes")
        return content
