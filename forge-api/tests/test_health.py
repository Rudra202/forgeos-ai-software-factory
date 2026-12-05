from fastapi.testclient import TestClient

import forge_control
from app.core.config import Settings
from app.main import create_app


def _client(**settings) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, **settings)))


def test_health_ok_and_reports_versions() -> None:
    res = _client().get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["control_version"] == forge_control.__version__


def test_health_exposes_no_configuration() -> None:
    body = _client(llm_provider="mock", secret_key="s3cr3t-value").get("/api/v1/health").text
    assert "s3cr3t" not in body and "mock" not in body


def test_docs_disabled_in_production() -> None:
    assert _client(env="production").get("/api/docs").status_code == 404
    assert _client(env="development").get("/api/docs").status_code == 200


def test_secrets_masked_in_settings_repr() -> None:
    s = Settings(_env_file=None, secret_key="s3cr3t-value", llm_api_key="sk-abc")
    assert "s3cr3t" not in repr(s) and "sk-abc" not in repr(s)


def test_settings_defaults_are_safe() -> None:
    s = Settings(_env_file=None)
    assert s.execution_mode == "disabled"
    assert s.llm_provider == "mock" and s.decision_engine == "mock"
