"""Server-side settings, read from environment variables (prefix ``FORGE_``) or a local ``.env``.

Secrets are typed as ``SecretStr`` so they are masked in reprs and logs. Nothing here is ever
sent to the browser.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FORGE_", env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    #: Required from Phase 2 onward; optional now so the app boots without a database.
    database_url: SecretStr | None = None
    secret_key: SecretStr | None = None
    ui_origin: str = "http://localhost:3000"

    llm_provider: str = "mock"
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None

    decision_engine: str = "mock"
    jev_base_url: str | None = None
    jev_api_key: SecretStr | None = None

    execution_mode: Literal["disabled", "static", "docker"] = "disabled"


@lru_cache
def get_settings() -> Settings:
    return Settings()
