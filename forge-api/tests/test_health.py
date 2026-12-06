from fastapi.testclient import TestClient

import forge_control
from app.core.config import Settings
from app.main import create_app


def _client(**settings) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, **settings)))


def test_health_without_database() -> None:
    with _client() as c:
        body = c.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["database"] == "not_configured"
    assert body["control_version"] == forge_control.__version__


def test_health_with_database(app) -> None:
    with TestClient(app) as c:
        assert c.get("/api/v1/health").json()["database"] == "ok"


def test_health_exposes_no_configuration() -> None:
    with _client(llm_provider="mock", jev_api_key="s3cr3t-value") as c:
        body = c.get("/api/v1/health").text
    assert "s3cr3t" not in body and "mock" not in body


def test_docs_disabled_in_production() -> None:
    # Production refuses implicit defaults, so this app gets explicit (never-connected) production settings.
    prod = {"env": "production", "allowed_origins": ["https://forge.example.com"],
            "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/unused_test"}
    assert _client(**prod).get("/api/docs").status_code == 404
    assert _client(env="development").get("/api/docs").status_code == 200


def test_secrets_masked_in_settings_repr() -> None:
    s = Settings(_env_file=None, jev_api_key="s3cr3t-value", llm_api_key="sk-abc",
                 database_url="postgresql+psycopg://u:dbpass123@h/db")
    assert "s3cr3t" not in repr(s) and "sk-abc" not in repr(s) and "dbpass123" not in repr(s)


def test_settings_defaults_are_safe() -> None:
    s = Settings(_env_file=None)
    assert s.execution_mode == "disabled"
    assert s.llm_provider == "mock" and s.decision_engine == "rules"
    assert s.cookie_secure is False and Settings(_env_file=None, env="production").cookie_secure is True
