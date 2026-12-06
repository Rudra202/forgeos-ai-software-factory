"""GitHub integration: provider port, the real GitHub App provider and a labelled mock.

``build_github_provider`` turns settings into a provider (or None when disabled). It never falls back
silently: an enabled but misconfigured provider raises, and app startup refuses to continue.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.integrations.github.base import (
    READ_ONLY_PERMISSIONS,
    GitHubArchiveTooLarge,
    GitHubAuthError,
    GitHubError,
    GitHubNotFound,
    GitHubProvider,
    GitHubRateLimited,
    GitHubUnavailable,
    Installation,
    InstallationToken,
    Repository,
    RepositoryPage,
)

__all__ = [
    "READ_ONLY_PERMISSIONS", "GitHubArchiveTooLarge", "GitHubAuthError", "GitHubError", "GitHubNotFound",
    "GitHubProvider", "GitHubRateLimited", "GitHubSelection", "GitHubUnavailable", "Installation",
    "InstallationToken", "Repository", "RepositoryPage", "build_github_provider",
]


@dataclass(frozen=True)
class GitHubSelection:
    provider: GitHubProvider | None
    mode: str
    simulated: bool
    #: Why GitHub is unavailable (disabled), for the UI. Never contains secrets.
    reason: str | None = None


def build_github_provider(settings: Settings) -> GitHubSelection:
    if settings.github_provider == "disabled":
        return GitHubSelection(None, "disabled", False,
                               "GitHub integration is disabled (FORGE_GITHUB_PROVIDER=disabled). See docs/github-integration.md.")
    if settings.github_provider == "mock":
        from app.integrations.github.mock import MockGitHubProvider

        return GitHubSelection(MockGitHubProvider(callback_url=settings.github_callback()), "mock", True)

    from app.integrations.github.app_provider import GitHubAppProvider

    if settings.github_private_key is not None:
        pem = settings.github_private_key.get_secret_value().replace("\\n", "\n")
    else:
        try:
            pem = settings.github_private_key_path.read_text(encoding="utf-8")  # type: ignore[union-attr]
        except OSError:
            raise GitHubError("FORGE_GITHUB_PRIVATE_KEY_PATH could not be read") from None
    provider = GitHubAppProvider(
        app_id=str(settings.github_app_id), app_slug=str(settings.github_app_slug),
        client_id=str(settings.github_client_id),
        client_secret=settings.github_client_secret.get_secret_value(),  # type: ignore[union-attr]
        private_key_pem=pem, callback_url=settings.github_callback(), api_url=settings.github_api_url,
        web_url=settings.github_web_url, timeout_s=settings.github_http_timeout_seconds,
    )
    return GitHubSelection(provider, "app", False)
