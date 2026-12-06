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
    assert info["decision_engine"] == "rules" and "JEV" in info["decision_fallback_reason"]
    # Docker requested, but it is unvalidated: nothing executes.
    assert info["execution_mode"] == "disabled" and info["executes_code"] is False
