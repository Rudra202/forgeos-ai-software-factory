"""Production configuration safety (Phase 3.1, audit finding 7)."""

import pytest
from pydantic import ValidationError

from app.core.config import SELECTABLE_PROVIDERS as ALL_PROVIDERS, Settings
from app.main import UnsafeConfiguration, create_app

DB = "postgresql+psycopg://forge:db-password-value@127.0.0.1:1/unused_test"
PROD = {"env": "production", "database_url": DB, "allowed_origins": ["https://forge.example.com"]}


def test_development_defaults_have_no_production_problems() -> None:
    assert Settings(_env_file=None).production_problems() == []
    assert Settings(_env_file=None, env="test").production_problems() == []


def test_explicit_safe_production_settings_start() -> None:
    settings = Settings(_env_file=None, **PROD)
    assert settings.production_problems() == []
    assert settings.cookie_secure is True and settings.session_cookie_name.startswith("__Host-")
    create_app(settings)  # builds without connecting


@pytest.mark.parametrize(("overrides", "fragment"), [
    ({"database_url": None}, "FORGE_DATABASE_URL"),
    ({"allowed_origins": ["http://forge.example.com"]}, "must use https"),
    ({"allowed_origins": ["https://localhost:3000"]}, "local address"),
    ({"allowed_origins": []}, "at least one origin"),
    ({"session_ttl_hours": 24 * 90}, "FORGE_SESSION_TTL_HOURS"),
    ({"trusted_proxies": ["0.0.0.0/0"]}, "FORGE_TRUSTED_PROXIES"),
])
def test_unsafe_production_settings_refuse_to_start(overrides, fragment) -> None:
    settings = Settings(_env_file=None, **{**PROD, **overrides})
    with pytest.raises(UnsafeConfiguration) as exc:
        create_app(settings)
    assert fragment in str(exc.value)
    assert "db-password-value" not in str(exc.value)  # names settings, never their values


def test_production_requires_explicit_origins() -> None:
    settings = Settings(_env_file=None, env="production", database_url=DB)
    assert any("set explicitly" in p for p in settings.production_problems())


def test_production_never_falls_back_to_the_mock_provider() -> None:
    settings = Settings(_env_file=None, **PROD, llm_provider="anthropic")  # no API key configured
    with pytest.raises(UnsafeConfiguration) as exc:
        create_app(settings)
    assert "refusing to fall back to the mock" in str(exc.value)
    # Development keeps the labelled fallback.
    create_app(Settings(_env_file=None, llm_provider="anthropic"))


@pytest.mark.parametrize("field,value", [
    ("llm_provider", "openai"), ("llm_provider", "anthropic-typo"), ("llm_model", "claude opus"),
    ("llm_model", "x" * 101), ("llm_model", "model;rm -rf"), ("llm_max_retries", 6), ("llm_max_retries", -1),
    ("llm_max_output_tokens", 0), ("engineering_max_active_jobs_per_workspace", 0),
    ("engineering_max_job_attempts", 0), ("engineering_max_job_attempts", -3)])
def test_llm_and_job_limit_settings_are_validated(field, value) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_free_tier_presets_are_accepted_and_paid_openrouter_models_rejected() -> None:
    s = Settings(_env_file=None, ai_enabled_providers=ALL_PROVIDERS, llm_provider=" OpenRouter ", llm_model="meta-llama/llama-3.3-70b-instruct:free")
    assert s.llm_provider == "openrouter" and s.llm_model.endswith(":free")
    assert Settings(_env_file=None, llm_provider="groq").llm_provider == "groq"
    assert Settings(_env_file=None, llm_provider="groq", llm_model="openai/gpt-oss-120b").llm_model
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="groq", llm_model="some-paid-model")
    for paid in ("openai/gpt-4o", "anthropic/claude-opus-4"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, ai_enabled_providers=ALL_PROVIDERS, llm_provider="openrouter", llm_model=paid)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_model="../../etc:free")


def test_provider_credentials_per_provider_with_groq_fallback() -> None:
    s = Settings(_env_file=None)
    assert s.provider_credentials() == {"groq": None, "gemini": None, "openrouter": None}
    assert s.gemini_free_tier_attested is False
    s = Settings(_env_file=None, ai_enabled_providers=ALL_PROVIDERS, llm_provider="groq", llm_api_key="legacy-groq", gemini_api_key="g-key", openrouter_api_key=" ")
    assert s.provider_credentials() == {"groq": "legacy-groq", "gemini": "g-key", "openrouter": None}
    s = Settings(_env_file=None, llm_provider="groq", llm_api_key="legacy", groq_api_key="explicit")
    assert s.provider_credentials()["groq"] == "explicit"
    # The legacy key is never handed to a provider it was not configured for.
    assert Settings(_env_file=None, llm_provider="anthropic", llm_api_key="claude").provider_credentials()["groq"] is None
    assert "g-key" not in repr(Settings(_env_file=None, gemini_api_key="g-key"))


def test_llm_and_job_limit_defaults_are_conservative() -> None:
    s = Settings(_env_file=None)
    assert s.llm_provider == "mock" and s.llm_model is None and s.engineering_use_llm is False
    assert s.llm_max_retries == 2 and s.engineering_max_active_jobs_per_workspace == 10
    assert s.engineering_max_job_attempts == 3
    assert Settings(_env_file=None, llm_provider=" Anthropic ", llm_model="").llm_provider == "anthropic"
    assert Settings(_env_file=None, llm_model=" claude-opus-5-5 ").llm_model == "claude-opus-5-5"
    assert Settings(_env_file=None, engineering_max_job_attempts=5).engineering_max_job_attempts == 5


@pytest.mark.parametrize("origin", ["forge.example.com", "ftp://forge.example.com", "https://forge.example.com/app",
                                    "https://user:pw@forge.example.com", "https://forge.example.com?x=1"])
def test_malformed_origins_rejected_in_every_environment(origin) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_origins=[origin])


def test_origins_normalised() -> None:
    assert Settings(_env_file=None, allowed_origins=["HTTPS://Forge.Example.com/"]).allowed_origins == [
        "https://forge.example.com"]


@pytest.mark.parametrize("field", ["run_workers", "max_active_runs_global", "register_max_per_ip",
                                   "login_max_failures_per_ip", "max_events_per_run"])
def test_limits_must_be_positive(field) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})


def test_unused_secret_key_setting_removed() -> None:
    assert "secret_key" not in Settings.model_fields


def test_workspace_execution_cap_leaves_a_worker_for_others() -> None:
    assert Settings(_env_file=None, run_workers=2).running_runs_per_workspace == 1
    assert Settings(_env_file=None, run_workers=4).running_runs_per_workspace == 3
    assert Settings(_env_file=None, run_workers=1).running_runs_per_workspace == 1
    assert Settings(_env_file=None, run_workers=4, max_running_runs_per_workspace=9).running_runs_per_workspace == 4


def test_blank_values_mean_unset(tmp_path) -> None:
    """A copied .env.example (blank secrets/paths) must not produce empty secrets or a '.' key path."""
    env = tmp_path / ".env"
    env.write_text("FORGE_CREDENTIAL_ENCRYPTION_KEY=\nFORGE_GITHUB_PRIVATE_KEY_PATH=\nFORGE_LLM_API_KEY=\n"
                   "FORGE_GITHUB_CALLBACK_URL=\n", encoding="utf-8")
    s = Settings(_env_file=env)
    assert s.credential_encryption_key is None and s.github_private_key_path is None
    assert s.llm_api_key is None and s.github_callback_url is None


def test_env_example_template_is_valid_and_safe() -> None:
    from app.core.config import REPO_ROOT

    s = Settings(_env_file=REPO_ROOT / ".env.example")
    assert s.github_provider == "disabled" and s.credential_encryption_key is None
    assert s.production_problems() == [] and s.github_problems() == []
