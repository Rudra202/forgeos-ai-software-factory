"""Server-side settings, read from ``FORGE_*`` environment variables or the repo-root ``.env``.

Secrets are typed ``SecretStr`` so they are masked in reprs and logs. Nothing here is sent to the browser.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FORGE_", env_file=REPO_ROOT / ".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr | None = None
    #: Used only by the automated test suite; must point at a database whose name ends in "_test".
    test_database_url: SecretStr | None = None
    secret_key: SecretStr | None = None

    #: Browser origins allowed to make state-changing requests (CSRF/Origin validation).
    allowed_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    #: Peers whose X-Forwarded-For header is trusted (the local Next.js proxy).
    trusted_proxies: list[str] = ["127.0.0.1", "::1"]

    session_ttl_hours: int = 168
    login_max_failures: int = 10
    login_window_seconds: int = 300

    llm_provider: str = "mock"
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None

    #: rules (default, deterministic) | mock | jev (adapter + rule fallback)
    decision_engine: str = "rules"
    decision_timeout_seconds: float = 5.0
    jev_base_url: str | None = None
    jev_api_key: SecretStr | None = None

    execution_mode: Literal["disabled", "static", "docker"] = "disabled"
    #: Background threads executing workflow runs in this API process.
    run_workers: int = 2
    #: Queued + running runs allowed per project at once (each run makes LLM calls and occupies a worker).
    #: Runs paused for approval don't count. Starting more returns 429.
    max_active_runs_per_project: int = 5

    @property
    def cookie_secure(self) -> bool:
        return self.env == "production"

    @property
    def session_cookie_name(self) -> str:
        # The __Host- prefix makes browsers enforce Secure, Path=/ and no Domain attribute.
        return "__Host-forge_session" if self.cookie_secure else "forge_session"


@lru_cache
def get_settings() -> Settings:
    return Settings()
