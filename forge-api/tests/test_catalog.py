API = "/api/v1"


def test_agent_registry_listing(user_a) -> None:
    agents = user_a.get(f"{API}/agents").json()
    keys = {a["key"] for a in agents}
    assert keys == {"project_manager", "architect", "developer", "tester", "reviewer", "security_auditor"}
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
    assert info["llm_provider"] == "mock" and info["llm_simulated"] is True
    assert info["decision_simulated"] is True
    assert info["execution_mode"] == "disabled" and info["executes_code"] is False
