"""Correlation IDs, generic error bodies and the tenant-scoped platform status (Phase 7, part C)."""

import logging

from fastapi.testclient import TestClient

API = "/api/v1"


def test_every_response_carries_a_safe_request_id(make_client) -> None:
    client = make_client()
    generated = client.get(f"{API}/health").headers["x-request-id"]
    assert len(generated) == 32 and generated.isalnum()
    assert client.get(f"{API}/health", headers={"X-Request-ID": "trace-1234-abcd"}).headers["x-request-id"] == "trace-1234-abcd"
    for unsafe in ("<script>", "a b c d e f g h", "x" * 200, "short"):
        echoed = client.get(f"{API}/health", headers={"X-Request-ID": unsafe}).headers["x-request-id"]
        assert echoed != unsafe and len(echoed) == 32
    refused = client.post(f"{API}/workspaces", json={"name": "x"}, headers={"X-Forge-Request": ""})  # CSRF refusal
    assert refused.headers.get("x-request-id")


def test_unexpected_errors_are_generic_with_a_reference_and_logged_with_it(app, caplog) -> None:
    def boom() -> None:
        raise RuntimeError("secret detail: /home/forge/.env password=hunter2")

    app.add_api_route(f"{API}/_test_boom", boom)
    with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR, logger="forgeos"):
        res = c.get(f"{API}/_test_boom", headers={"X-Request-ID": "ref-abcdef123"})
    assert res.status_code == 500
    assert res.json() == {"detail": "Internal server error", "reference": "ref-abcdef123"}
    assert "hunter2" not in res.text and ".env" not in res.text
    record = next(r for r in caplog.records if "Unhandled error" in r.getMessage())
    assert record.request_id == "ref-abcdef123"


def test_platform_status_counts_only_the_callers_workspaces(user_a, user_b, sync_engine) -> None:
    from sqlalchemy import text

    ws_b = user_b.post(f"{API}/workspaces", json={"name": "B"}).json()
    proj_b = user_b.post(f"{API}/workspaces/{ws_b['id']}/projects", json={"name": "B"}).json()
    with sync_engine.begin() as c:
        # 'running' (not 'queued'), so the live dispatcher in this app doesn't pick it up.
        c.execute(text("INSERT INTO workflow_runs (id, project_id, workflow_key, workflow_version, task, status, provider, "
                       "provider_simulated) VALUES (gen_random_uuid(), :p, 'feature_development', '1', 't', 'running', "
                       "'mock', true)"), {"p": proj_b["id"]})
    mine = user_a.get(f"{API}/platform/status").json()
    theirs = user_b.get(f"{API}/platform/status").json()
    assert mine["queues"]["runs"] == {} and theirs["queues"]["runs"] == {"running": 1}
    assert set(mine) == {"database", "workers", "queues", "github", "sandbox", "llm", "single_process"}
    assert "url" not in str(mine).lower() and "key" not in str(mine["github"]).lower()
    llm = mine["llm"]
    assert llm["provider"] == "mock" and llm["simulated"] is True and "patch_generation" in llm
    assert "api_key" not in str(llm).lower() and "sk-" not in str(llm)
