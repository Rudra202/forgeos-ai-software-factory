import pytest

API = "/api/v1"


def test_agent_registry_listing(user_a) -> None:
    agents = user_a.get(f"{API}/agents").json()
    keys = {a["key"] for a in agents}
    assert keys == {"project_manager", "architect", "developer", "tester", "reviewer", "security_auditor",
                    "repository_explorer", "architecture_analyst", "dependency_analyst", "code_understanding",
                    "test_analyst", "documentation_analyst", "task_understanding", "requirement_decomposition",
                    "context_retrieval", "implementation_planner", "plan_reviewer", "patch_generator", "code_reviewer",
                    "validation_planner"}
    explorer = next(a for a in agents if a["key"] == "repository_explorer")
    assert explorer["required_tools"] == ["repo_snapshot"]
    patcher = next(a for a in agents if a["key"] == "patch_generator")
    assert patcher["required_tools"] == ["proposal_store", "repo_snapshot"]
    sec = next(a for a in agents if a["key"] == "security_auditor")
    assert sec["name"] == "Security Auditor" and "security" in sec["capabilities"]
    modes = {a["key"]: a["ai_mode"] for a in agents}
    picked = (modes["security_auditor"], modes["patch_generator"], modes["task_understanding"], modes["tester"])
    assert picked == ("model", "model", "model_reasoning", "runner")


def test_workflow_registry_listing(user_a) -> None:
    workflows = {w["key"]: w for w in user_a.get(f"{API}/workflows").json()}
    assert set(workflows) == {"feature_development", "security_review"}
    steps = workflows["feature_development"]["steps"]
    assert [s["agent_key"] for s in steps] == ["project_manager", "architect", "developer", "tester", "reviewer"]
    assert [s["key"] for s in steps if s["requires_approval"]] == ["review"]


def test_platform_reports_simulated_components_honestly(user_a) -> None:
    info = user_a.get(f"{API}/platform").json()
    assert info["llm_provider"] == "mock" and info["llm_simulated"] is True and info["llm_fallback_reason"] is None
    assert info["decision_engine"] == "rules" and info["decision_simulated"] is False
    assert info["execution_mode"] == "disabled" and info["executes_code"] is False
    assert info["llm_requested"] == "mock" and info["llm_model"] is None and info["ai_patch_generation"] is False


def test_platform_reports_a_configured_real_provider_without_its_key(test_db_url, clean_db) -> None:
    pytest.importorskip("anthropic")
    from fastapi.testclient import TestClient

    from api_helpers import register
    from app.core.config import Settings
    from app.main import create_app

    key = "sk-ant-api03-" + "Z" * 40  # fake; building the client makes no request
    settings = Settings(_env_file=None, env="test", database_url=test_db_url, llm_provider="anthropic",
                        llm_api_key=key, llm_model="claude-opus-5-5", engineering_use_llm=True)
    with TestClient(create_app(settings), headers={"X-Forge-Request": "1"}) as c:
        register(c, "realprovider@example.com")
        info = c.get(f"{API}/platform").json()
        status = c.get(f"{API}/platform/status").json()
    assert info["llm_provider"] == "anthropic" and info["llm_simulated"] is False and info["llm_fallback_reason"] is None
    assert info["llm_model"] == "claude-opus-5-5" and info["ai_patch_generation"] is True
    assert status["llm"]["provider"] == "anthropic" and status["llm"]["simulated"] is False
    assert key not in str(info) and key not in str(status) and "Z" * 20 not in str(status)


def test_platform_reports_provider_fallback(test_db_url, clean_db) -> None:
    from fastapi.testclient import TestClient

    from api_helpers import register
    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(_env_file=None, env="test", database_url=test_db_url, llm_provider="anthropic",
                        decision_engine="jev", execution_mode="docker")
    with TestClient(create_app(settings), headers={"X-Forge-Request": "1"}) as c:
        register(c, "fallback@example.com")
        info = c.get(f"{API}/platform").json()
    assert info["llm_provider"] == "mock" and info["llm_simulated"] is True
    assert "FORGE_LLM_API_KEY" in info["llm_fallback_reason"]
    assert info["llm_requested"] == "anthropic" and info["llm_model"] is None  # no model claimed while on mock
    assert info["decision_engine"] == "rules" and "JEV" in info["decision_fallback_reason"]
    # Docker requested, but it is unvalidated: nothing executes.
    assert info["execution_mode"] == "disabled" and info["executes_code"] is False
