"""Server-side settings, read from ``FORGE_*`` environment variables or the repo-root ``.env``.

Secrets are typed ``SecretStr`` so they are masked in reprs and logs. Nothing here is sent to the browser.

Development and production differ deliberately:

* Field validators below run in every environment and reject malformed values (bad origins, bad
  proxy networks, non-positive limits).
* ``production_problems`` lists settings that are acceptable for local development but unsafe in
  production (localhost origins, missing database, implicit defaults). ``app.main.create_app`` refuses
  to start in production while any problem remains; nothing silently falls back to a dev default.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

DEV_ALLOWED_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
GITHUB_CALLBACK_PATH = "/api/v1/github/callback"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"}


def _is_local_host(host: str) -> bool:
    return host in _LOCAL_HOSTS or host.endswith(".localhost")


LLM_PROVIDERS = ("mock", "anthropic", "groq", "openrouter")
#: Providers users can pick per request (the forge-control ProviderPool); FORGE_AI_ENABLED_PROVIDERS picks the active ones.
SELECTABLE_PROVIDERS = ("groq", "gemini", "openrouter")


class Settings(BaseSettings):
    # env_ignore_empty: a blank value (e.g. copied from .env.example) means "unset", never an empty secret/path.
    model_config = SettingsConfigDict(env_prefix="FORGE_", env_file=REPO_ROOT / ".env", extra="ignore",
                                      env_ignore_empty=True)

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr | None = None
    #: Used only by the automated test suite; must point at a database whose name ends in "_test".
    test_database_url: SecretStr | None = None

    #: Browser origins allowed to make state-changing requests (CSRF/Origin validation). The default is
    #: for local development only; production must set it explicitly (https, non-local).
    allowed_origins: list[str] = DEV_ALLOWED_ORIGINS
    #: Proxies (IP addresses or CIDR networks) whose ``X-Forwarded-For`` header is honoured. Empty by
    #: default: the client IP is the TCP peer and X-Forwarded-For is ignored. Only list a proxy when an
    #: edge proxy in front of it overwrites or appends the real client address (see SECURITY.md).
    trusted_proxies: list[str] = []

    session_ttl_hours: int = 168

    #: Failed logins allowed per email within the window (per process; see SECURITY.md).
    login_max_failures: int = 10
    #: Failed logins allowed per client IP within the window. Higher than the per-email limit because
    #: every client behind an untrusted proxy shares one IP bucket.
    login_max_failures_per_ip: int = 50
    login_window_seconds: int = 300

    #: Registration attempts (successful or refused) per client IP within the window.
    register_max_per_ip: int = 20
    #: Registration attempts across all clients within the window (automated sign-up protection).
    register_max_global: int = 200
    register_window_seconds: int = 3600

    #: Failed "add member" lookups (unknown email) one user may make within the window. Bounds how
    #: fast an account can probe which emails are registered.
    member_lookup_max_failures: int = 20
    member_lookup_window_seconds: int = 3600

    llm_provider: str = "mock"
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    #: Bounded SDK retries (0-5) and the cap on output tokens per request; every request also has a timeout.
    llm_max_retries: int = 2
    llm_max_output_tokens: int = 16_000
    #: Per-provider keys for user-selectable free-tier providers (never logged or returned). FORGE_LLM_API_KEY still
    #: serves as the Groq key when FORGE_LLM_PROVIDER=groq and FORGE_GROQ_API_KEY is unset.
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    #: Gemini is free only on a Google project WITHOUT billing, which no API can verify: the operator must attest it.
    #: While false, Gemini can be listed and connection-tested but never called.
    gemini_free_tier_attested: bool = False
    #: Which selectable providers are active (FORGE_AI_ENABLED_PROVIDERS, JSON list). Others are hidden from
    #: GET /ai/providers, refused with 422 when selected, and get no credentials even if a key is set. Their adapters
    #: stay in forge-control for reactivation (e.g. '["groq","openrouter"]').
    ai_enabled_providers: tuple[str, ...] = ("groq",)

    #: rules (default, deterministic) | mock | jev (adapter + rule fallback)
    decision_engine: str = "rules"
    decision_timeout_seconds: float = 5.0
    jev_base_url: str | None = None
    jev_api_key: SecretStr | None = None

    execution_mode: Literal["disabled", "static", "docker"] = "disabled"
    #: Background threads executing workflow runs in this API process.
    run_workers: int = 2
    #: Runs of one workspace that may execute at the same time. Default: all workers but one, so another
    #: workspace always finds a free worker. 0 means "use the default".
    max_running_runs_per_workspace: int = 0

    # Active (queued + running) run quotas. Runs paused for approval don't count. Exceeding one returns 429.
    max_active_runs_per_project: int = 5
    max_active_runs_per_workspace: int = 10
    max_active_runs_per_user: int = 10
    max_active_runs_global: int = 50

    #: Times one run may be retried after failing; afterwards a new run must be started.
    max_run_retries: int = 3
    #: Events stored per run (all attempts together). Further non-lifecycle events are dropped.
    max_events_per_run: int = 5000

    # --- credential encryption (AES-256-GCM; see app/security/credentials.py) ------------------------
    #: Active key, ``<key id>:<base64url 32-byte key>``. No default: required whenever GitHub is enabled.
    credential_encryption_key: SecretStr | None = None
    #: Retired keys still accepted for decryption during rotation (same format).
    credential_decryption_keys: list[SecretStr] = []

    # --- GitHub (see docs/github-integration.md) ------------------------------------------------------
    #: disabled (default) | mock (deterministic fixtures, labelled simulated; never in production) | app
    github_provider: Literal["disabled", "mock", "app"] = "disabled"
    github_app_id: str | None = None
    #: The App's URL slug (github.com/apps/<slug>), used to start installation.
    github_app_slug: str | None = None
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    #: The App's private key (PEM). Alternatively ``github_private_key_path``.
    github_private_key: SecretStr | None = None
    github_private_key_path: Path | None = None
    #: Must be ``<allowed origin>/api/v1/github/callback`` and registered as the App's callback/setup URL.
    github_callback_url: str | None = None
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    #: GitHub-calling requests (repository listing, linking, snapshot requests) per user per minute.
    github_requests_per_minute: int = 30
    github_state_ttl_seconds: int = 600
    github_http_timeout_seconds: float = 30.0

    #: Webhook secret configured on the GitHub App. Unset = the webhook endpoint is disabled (404).
    github_webhook_secret: SecretStr | None = None
    #: Largest webhook body accepted (GitHub caps payloads at 25 MB; push payloads are usually small).
    github_webhook_max_body_bytes: int = 5 * 1024 * 1024

    # --- snapshot retention (see docs/github-integration.md#snapshot-retention) -----------------------
    #: Completed/failed snapshots kept per repository link, newest first. 0 (default) = retention disabled:
    #: nothing is ever deleted automatically.
    snapshot_retention_keep: int = 0
    #: Snapshots younger than this are never deleted, whatever ``snapshot_retention_keep`` says.
    snapshot_retention_min_age_days: int = 30

    # --- repository intelligence (docs/repository-intelligence.md) -----------------------------------------
    #: Files listed per analysis (metadata only); beyond it the listing is reported as truncated.
    intelligence_max_files_listed: int = 50_000
    #: Files whose content an analysis may read, bytes per file, and bytes overall.
    intelligence_max_files_read: int = 400
    intelligence_max_file_bytes: int = 256 * 1024
    intelligence_max_total_bytes: int = 16 * 1024 * 1024
    #: Analysis requests (incl. retries) per user per hour (database-backed).
    intelligence_max_requests_per_hour: int = 20
    #: Single-file "explain" requests per user per minute (in process).
    intelligence_explain_per_minute: int = 60
    intelligence_workers: int = 1
    #: Add an AI-written overview through the configured LLM provider. Off by default; never required.
    intelligence_use_llm: bool = False

    # --- engineering execution (docs/engineering-execution.md) ------------------------------------------------
    #: New engineering tasks per user per hour, and plan/patch/review/revision requests per user per hour
    #: (both database-backed).
    engineering_max_tasks_per_hour: int = 30
    engineering_max_requests_per_hour: int = 60
    engineering_workers: int = 1
    #: Queued + running engineering jobs per workspace (bounded queue; keeps one workspace from starving others),
    #: and total attempts per job (first run + manual retries).
    engineering_max_active_jobs_per_workspace: int = 10
    engineering_max_job_attempts: int = 3
    #: Ask the configured LLM provider for code edits. Off by default: patches are then clearly labelled
    #: placeholders. Repository text sent to a provider is secret-redacted and marked untrusted.
    engineering_use_llm: bool = False

    # --- app builder (docs/app-builder.md) -----------------------------------------------------------------------
    #: Generation/modification/restore requests per user per hour (database-backed), queued + running builds per
    #: workspace, worker threads, and the per-request model timeout. The builder uses the configured LLM provider;
    #: without one it produces the clearly labelled demo template (never presented as AI output).
    app_builder_max_requests_per_hour: int = 30
    app_builder_max_active_per_workspace: int = 3
    app_builder_workers: int = 1
    app_builder_timeout_seconds: int = 300
    #: Agent pipeline: AI review of the generated files, and how many improve rounds may follow error findings
    #: (0..2). At most 3 + rounds model calls per build.
    app_builder_ai_review: bool = True
    app_builder_max_improve_rounds: int = 1
    #: Preview runtime: ``disabled`` (default) or ``container`` (detection only; no runtime is validated, so previews
    #: are recorded as ``blocked`` and nothing is ever executed). Preview records expire after the TTL.
    app_builder_preview_provider: str = "disabled"
    app_builder_preview_ttl_seconds: int = 900

    # --- execution and patch application (docs/execution-engine.md) --------------------------------------------
    # The sandbox provider follows ``execution_mode``: only a validated runtime may execute, and none exists yet.
    execution_workers: int = 1
    #: Queued/running execution jobs (apply, rollback, test) per project and per workspace (429 beyond).
    execution_max_active_per_project: int = 3
    execution_max_active_per_workspace: int = 5
    #: Running jobs per workspace at once, so one workspace can't occupy every worker.
    execution_max_running_per_workspace: int = 1
    #: Application, rollback and execution requests per user per hour (database-backed).
    execution_max_requests_per_hour: int = 60
    #: Explicit retention (scripts/working_copy_retention.py only): discard working copies of finished tasks after N
    #: days and execution logs after N days. 0 disables.
    working_copy_retention_days: int = 0
    execution_log_retention_days: int = 30

    # --- repository ingestion limits ------------------------------------------------------------------
    ingest_max_archive_bytes: int = 100 * 1024 * 1024
    ingest_max_total_bytes: int = 200 * 1024 * 1024
    ingest_max_files: int = 10_000
    ingest_max_file_bytes: int = 1024 * 1024
    #: Snapshot requests per user per hour (database-backed).
    ingest_max_requests_per_hour: int = 20
    ingest_workers: int = 1

    @field_validator("allowed_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        cleaned = []
        for origin in value:
            parts = urlsplit(origin.strip())
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError(f"allowed origin must be http(s)://host[:port], got {origin!r}")
            if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
                raise ValueError(f"allowed origin must not contain a path, query or credentials: {origin!r}")
            cleaned.append(f"{parts.scheme}://{parts.netloc}".lower())
        return cleaned

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxies(cls, value: list[str]) -> list[str]:
        for entry in value:
            try:
                ipaddress.ip_network(entry.strip(), strict=False)
            except ValueError:
                raise ValueError(f"trusted proxy must be an IP address or CIDR network, got {entry!r}") from None
        return [e.strip() for e in value]

    @field_validator(
        "session_ttl_hours", "login_max_failures", "login_max_failures_per_ip", "login_window_seconds",
        "register_max_per_ip", "register_max_global", "register_window_seconds", "member_lookup_max_failures",
        "member_lookup_window_seconds", "run_workers", "max_active_runs_per_project",
        "max_active_runs_per_workspace", "max_active_runs_per_user", "max_active_runs_global",
        "max_events_per_run", "github_requests_per_minute", "github_state_ttl_seconds", "ingest_max_archive_bytes",
        "ingest_max_total_bytes", "ingest_max_files", "ingest_max_file_bytes", "ingest_max_requests_per_hour",
        "ingest_workers", "github_webhook_max_body_bytes", "intelligence_max_files_listed", "intelligence_max_files_read",
        "intelligence_max_file_bytes", "intelligence_max_total_bytes", "intelligence_max_requests_per_hour",
        "intelligence_explain_per_minute", "intelligence_workers", "engineering_max_tasks_per_hour",
        "engineering_max_requests_per_hour", "engineering_workers", "engineering_max_active_jobs_per_workspace",
        "engineering_max_job_attempts", "execution_workers",
        "execution_max_active_per_project", "execution_max_active_per_workspace", "execution_max_running_per_workspace",
        "execution_max_requests_per_hour", "app_builder_max_requests_per_hour", "app_builder_max_active_per_workspace",
        "app_builder_workers", "app_builder_timeout_seconds", "app_builder_preview_ttl_seconds",
    )
    @classmethod
    def _positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator("app_builder_max_improve_rounds")
    @classmethod
    def _improve_rounds(cls, value: int) -> int:
        if not 0 <= value <= 2:
            raise ValueError("must be between 0 and 2")
        return value

    @field_validator("app_builder_preview_provider")
    @classmethod
    def _preview_provider(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in ("disabled", "container"):
            raise ValueError("must be 'disabled' or 'container'")
        return value

    @field_validator("llm_provider")
    @classmethod
    def _llm_provider(cls, value: str) -> str:
        value = (value or "mock").strip().lower()
        if value not in LLM_PROVIDERS:
            raise ValueError("must be one of: " + ", ".join(LLM_PROVIDERS))
        return value

    @field_validator("llm_model")
    @classmethod
    def _llm_model(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if len(value) > 100 or not all(c.isalnum() or c in "-._:@/" for c in value) or ".." in value:
            raise ValueError("must be a model ID such as 'claude-opus-5-5' (letters, digits, - . _ : @ /; max 100)")
        return value

    @model_validator(mode="after")
    def _llm_free_only(self) -> Settings:
        # Free-tier presets must never reach a paid model (same check forge-control applies when building the provider).
        if self.llm_provider in ("groq", "openrouter") and self.llm_model:
            from forge_control.providers.openai_compat import check_free_model

            check_free_model(self.llm_provider, self.llm_model)  # PaidModelBlocked is a ValueError
        return self

    @field_validator("ai_enabled_providers")
    @classmethod
    def _known_selectable_providers(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(dict.fromkeys(v.strip().lower() for v in value if v.strip()))
        unknown = [v for v in cleaned if v not in SELECTABLE_PROVIDERS]
        if unknown:
            raise ValueError("unknown provider(s): " + ", ".join(unknown) + "; allowed: " + ", ".join(SELECTABLE_PROVIDERS))
        return cleaned

    @model_validator(mode="after")
    def _default_provider_enabled(self) -> Settings:
        # The server default must not quietly route work to a provider that is switched off.
        if self.llm_provider in SELECTABLE_PROVIDERS and self.llm_provider not in self.ai_enabled_providers:
            raise ValueError(f"FORGE_LLM_PROVIDER={self.llm_provider} is not in FORGE_AI_ENABLED_PROVIDERS")
        return self

    @field_validator("llm_max_retries")
    @classmethod
    def _llm_retries(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("must be between 0 and 5")
        return value

    @field_validator("llm_max_output_tokens")
    @classmethod
    def _llm_tokens(cls, value: int) -> int:
        if not 1 <= value <= 64_000:
            raise ValueError("must be between 1 and 64000")
        return value

    @field_validator("max_run_retries", "max_running_runs_per_workspace", "snapshot_retention_keep",
                     "snapshot_retention_min_age_days")
    @classmethod
    def _non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @field_validator("github_api_url", "github_web_url")
    @classmethod
    def _check_github_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
            raise ValueError(f"GitHub URL must be http(s)://host[/path], got {value!r}")
        return value.rstrip("/")

    def github_callback(self) -> str:
        """The effective OAuth/setup callback URL (mock mode defaults to the first allowed origin)."""
        if self.github_callback_url:
            return self.github_callback_url
        return f"{self.allowed_origins[0]}{GITHUB_CALLBACK_PATH}" if self.allowed_origins else ""

    def github_problems(self) -> list[str]:
        """Why the GitHub settings are unusable (any environment). Names settings, never values."""
        if self.github_provider == "disabled":
            return []
        problems = []
        if self.credential_encryption_key is None:
            problems.append("FORGE_CREDENTIAL_ENCRYPTION_KEY must be set when FORGE_GITHUB_PROVIDER is enabled")
        callback = urlsplit(self.github_callback())
        origin = f"{callback.scheme}://{callback.netloc}".lower() if callback.netloc else ""
        if callback.path != GITHUB_CALLBACK_PATH or callback.query or origin not in self.allowed_origins:
            problems.append(f"FORGE_GITHUB_CALLBACK_URL must be an allowed origin followed by {GITHUB_CALLBACK_PATH}")
        if self.github_provider == "app":
            for name in ("github_app_id", "github_app_slug", "github_client_id", "github_client_secret"):
                if not getattr(self, name):
                    problems.append(f"FORGE_{name.upper()} must be set for the GitHub App provider")
            if self.github_private_key is None and self.github_private_key_path is None:
                problems.append("FORGE_GITHUB_PRIVATE_KEY or FORGE_GITHUB_PRIVATE_KEY_PATH must be set")
        if self.github_webhook_secret is not None and len(self.github_webhook_secret.get_secret_value()) < 20:
            problems.append("FORGE_GITHUB_WEBHOOK_SECRET must be at least 20 characters (use a random value)")
        return problems

    @property
    def cookie_secure(self) -> bool:
        return self.env == "production"

    @property
    def session_cookie_name(self) -> str:
        # The __Host- prefix makes browsers enforce Secure, Path=/ and no Domain attribute.
        return "__Host-forge_session" if self.cookie_secure else "forge_session"

    @property
    def running_runs_per_workspace(self) -> int:
        """Effective per-workspace execution cap (never above the worker count)."""
        if self.max_running_runs_per_workspace:
            return min(self.max_running_runs_per_workspace, self.run_workers)
        return max(1, self.run_workers - 1)

    def provider_credentials(self) -> dict[str, str | None]:
        """Key per selectable provider (values are secrets: pass straight to the provider pool, never log them)."""
        def raw(value: SecretStr | None) -> str | None:
            return value.get_secret_value() if value is not None and value.get_secret_value().strip() else None

        groq = raw(self.groq_api_key) or (raw(self.llm_api_key) if self.llm_provider == "groq" else None)
        openrouter = raw(self.openrouter_api_key) or (raw(self.llm_api_key) if self.llm_provider == "openrouter" else None)
        keys = {"groq": groq, "gemini": raw(self.gemini_api_key), "openrouter": openrouter}
        # A disabled provider never receives its key, so nothing downstream can call it.
        return {k: (v if k in self.ai_enabled_providers else None) for k, v in keys.items()}

    def production_problems(self) -> list[str]:
        """Why these settings are unsafe for ``env=production`` (empty list = OK). Never includes secret values."""
        if self.env != "production":
            return []
        problems = []
        if self.database_url is None:
            problems.append("FORGE_DATABASE_URL must be set")
        if "allowed_origins" not in self.model_fields_set:
            problems.append("FORGE_ALLOWED_ORIGINS must be set explicitly (the default is for local development)")
        if not self.allowed_origins:
            problems.append("FORGE_ALLOWED_ORIGINS must list at least one origin")
        for origin in self.allowed_origins:
            parts = urlsplit(origin)
            if parts.scheme != "https":
                problems.append(f"allowed origin {origin} must use https in production")
            if parts.hostname and _is_local_host(parts.hostname):
                problems.append(f"allowed origin {origin} must not be a local address in production")
        if self.session_ttl_hours > 720:
            problems.append("FORGE_SESSION_TTL_HOURS must be at most 720 (30 days) in production")
        if any(ipaddress.ip_network(p, strict=False).prefixlen == 0 for p in self.trusted_proxies):
            problems.append("FORGE_TRUSTED_PROXIES must not trust every address (0.0.0.0/0 or ::/0)")
        if self.github_provider == "mock":
            problems.append("FORGE_GITHUB_PROVIDER=mock serves simulated repositories; not allowed in production")
        if self.github_provider == "app":
            for name in ("github_api_url", "github_web_url"):
                if urlsplit(getattr(self, name)).scheme != "https":
                    problems.append(f"FORGE_{name.upper()} must use https in production")
            if urlsplit(self.github_callback()).scheme != "https":
                problems.append("FORGE_GITHUB_CALLBACK_URL must use https in production")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
