"""Phase 2 (Contract C): provider list/test routes, per-request provider selection, App Builder rebuild with another
provider, and engineering failed-step recovery (pause on a model failure → resume with another provider).

The provider pool is a stub exposing ``available/get/test_connection`` (no network); models are ``MockProvider``s
renamed to the selected provider. Nothing is executed and no real model is called.
"""

from __future__ import annotations

import json

import pytest
from forge_control.engineering.generation import PATCH_SYSTEM_INSTRUCTIONS
from forge_control.providers import ProviderError
from forge_control.providers.mock import MockProvider
from forge_control.providers.pool import ConnectionResult, ProviderInfo, ProviderUnavailable
from test_appbuilder_agent_api import FakeAgent, add_member, agent, create, wait, workspace  # noqa: F401
from test_engineering_api import API, planned, repo, settings, wait_idle  # noqa: F401

from app.services import ai_providers


class NamedMock(MockProvider):
    def __init__(self, name: str, model: str, responder=None) -> None:
        super().__init__(responder)
        self.name, self.model = name, model


def valid_edit(request):
    if request.messages[0].content.startswith(PATCH_SYSTEM_INSTRUCTIONS):
        edit = {"path": "app/services/orders.py", "search": "def list_orders():", "replace": "def list_orders():  # ok"}
        return json.dumps({"summary": "Annotate", "edits": [json.dumps(edit)]})
    return MockProvider._default_text(request)


class StubPool:
    def __init__(self) -> None:
        self.built: dict[tuple[str, str], NamedMock] = {}
        self.tests: list[tuple[str, str | None]] = []

    def available(self):
        return [ProviderInfo("groq", "Groq", True, ("openai/gpt-oss-20b",), "openai/gpt-oss-20b", "verified", None),
                ProviderInfo("gemini", "Gemini", True, ("gemini-2.0-flash",), "gemini-2.0-flash", "unverified",
                             "Needs FORGE_GEMINI_FREE_TIER_ATTESTED=true"),
                ProviderInfo("openrouter", "OpenRouter", False, (), "x/y:free", "unverified", None)]

    def get(self, provider, model=None):
        if provider == "gemini":
            raise ProviderUnavailable("Gemini real calls are blocked until FORGE_GEMINI_FREE_TIER_ATTESTED=true")
        if provider == "openrouter":
            raise ProviderUnavailable("OpenRouter is not configured (no API key)")
        if provider != "groq":
            raise ValueError(f"Unknown provider: {provider!r}")
        model = model or "openai/gpt-oss-20b"
        if model != "openai/gpt-oss-20b":
            raise ValueError(f"{model} is not a free model")
        return self.built.setdefault((provider, model), NamedMock(provider, model, valid_edit))

    def test_connection(self, provider, model=None):
        self.tests.append((provider, model))
        ok = provider == "groq"
        return ConnectionResult(ok, "ok" if ok else "not_configured", "Reachable" if ok else "No API key", 12,
                                model or "openai/gpt-oss-20b", "verified" if ok else "unverified")


@pytest.fixture
def pool(app):
    stub = StubPool()
    app.state.provider_pool = stub
    for worker in (app.state.appbuilder_worker, app.state.engineering_worker):
        if worker is not None:
            worker.pool = stub
    return stub


# --- provider routes ------------------------------------------------------------------------------------------------


def test_list_providers_never_offers_mock_or_keys(pool, user_a, make_client):
    res = user_a.get(f"{API}/ai/providers")
    assert res.status_code == 200, res.text
    body = res.json()
    assert [p["key"] for p in body["providers"]] == ["groq", "gemini", "openrouter"]
    assert body["selection_available"] is True and body["default"]["mode"] in ("mock", "real")
    assert "api_key" not in json.dumps(body).lower()
    assert make_client().get(f"{API}/ai/providers").status_code == 401


def test_list_without_pool_reports_selection_unavailable(app, user_a):
    app.state.provider_pool = None
    body = user_a.get(f"{API}/ai/providers").json()
    assert body["providers"] == [] and body["selection_available"] is False
    assert user_a.post(f"{API}/ai/providers/groq/test", json={}).status_code == 409


def test_connection_test_is_rate_limited_and_validated(pool, user_a, monkeypatch):
    ok = user_a.post(f"{API}/ai/providers/groq/test", json={"model": "openai/gpt-oss-20b"})
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"provider": "groq", "ok": True, "kind": "ok", "message": "Reachable", "latency_ms": 12,
                         "model": "openai/gpt-oss-20b", "free_tier": "verified"}
    assert user_a.post(f"{API}/ai/providers/openrouter/test").json()["kind"] == "not_configured"
    assert user_a.post(f"{API}/ai/providers/nope/test", json={}).status_code == 422
    assert user_a.post(f"{API}/ai/providers/BAD!/test", json={}).status_code == 422
    monkeypatch.setattr(ai_providers, "MAX_TESTS_PER_HOUR", 2)
    limited = user_a.post(f"{API}/ai/providers/groq/test", json={})
    assert limited.status_code == 429 and limited.headers.get("Retry-After")
    assert len(pool.tests) == 2


# --- App Builder ----------------------------------------------------------------------------------------------------


class ProviderSpy(FakeAgent):
    """FakeAgent that records which provider the worker handed to the agent."""

    def __call__(self, provider, request, **kw):
        self.providers = getattr(self, "providers", []) + [provider]
        return super().__call__(provider, request, **kw)


def test_app_builder_create_validates_and_uses_the_selection(pool, agent, user_a):
    ws = workspace(user_a)
    body = {"workspace_id": ws["id"], "name": "Todo", "prompt": "A todo list app with filters"}
    assert user_a.post(f"{API}/app-builder/apps", json={**body, "provider": "gemini"}).status_code == 409
    assert user_a.post(f"{API}/app-builder/apps", json={**body, "provider": "groq", "model": "paid/x"}).status_code == 422
    assert user_a.post(f"{API}/app-builder/apps", json={**body, "model": "openai/gpt-oss-20b"}).status_code == 422
    spy = agent(ProviderSpy())
    res = user_a.post(f"{API}/app-builder/apps", json={**body, "provider": "groq"})
    assert res.status_code == 201, res.text
    pid = res.json()["project"]["id"]
    assert res.json()["version"]["selection"] == {"provider": "groq", "model": "openai/gpt-oss-20b"}
    wait(user_a, pid)
    assert spy.providers == [pool.built[("groq", "openai/gpt-oss-20b")]]
    v = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert v["status"] == "succeeded" and v["selection"]["provider"] == "groq"


def test_failed_version_can_be_rebuilt_with_another_provider(pool, agent, user_a, user_b):
    agent(FakeAgent(fail=ProviderError("free-tier limit", kind="rate_limit")))
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    wait(user_a, pid)
    base = f"{API}/projects/{pid}/app/versions"
    assert user_a.get(f"{base}/1").json()["status"] == "failed"
    add_member(user_a, ws["id"])  # bob: viewer
    assert user_b.post(f"{base}/1/rebuild", json={"provider": "groq"}).status_code == 403
    assert user_a.post(f"{base}/1/rebuild", json={"provider": "openrouter"}).status_code == 409
    spy = agent(ProviderSpy())
    res = user_a.post(f"{base}/1/rebuild", json={"provider": "groq"})
    assert res.status_code == 202, res.text
    assert res.json()["version"] == 2 and res.json()["kind"] == "generate"
    app = wait(user_a, pid)
    statuses = {v["version"]: v["status"] for v in app["versions"]}
    assert statuses == {1: "failed", 2: "succeeded"} and app["current_version"] == 2
    assert spy.calls[0]["request"] == "A todo list app with filters" and spy.providers[0].name == "groq"
    # Only a failed/cancelled LATEST version can be rebuilt.
    assert user_a.post(f"{base}/1/rebuild", json={}).status_code == 409
    assert user_a.post(f"{base}/2/rebuild", json={}).status_code == 409
    assert user_a.post(f"{base}/9/rebuild", json={}).status_code == 404


# --- engineering: selection + failed-step recovery -------------------------------------------------------------------


def test_engineering_model_failure_pauses_and_resumes_with_another_provider(repo, pool, app, user_a, sync_engine):
    worker = app.state.engineering_worker
    worker.use_llm = True
    default = worker.provider

    def broken(request):
        if request.messages[0].content.startswith(PATCH_SYSTEM_INSTRUCTIONS):
            raise ProviderError("rate limited", kind="rate_limit", retryable=True)
        return MockProvider._default_text(request)

    _ws, _proj, _snap, task = planned(user_a, "Recover")
    tid = task["id"]
    bad = user_a.post(f"{API}/engineering-tasks/{tid}/patches",
                      json={"plan_version": task["current_plan_version"], "provider": "gemini"})
    assert bad.status_code == 409  # not attested: refused before anything is queued
    default._responder = broken
    try:
        res = user_a.post(f"{API}/engineering-tasks/{tid}/patches", json={"plan_version": task["current_plan_version"]})
        assert res.status_code == 202, res.text
        task = wait_idle(user_a, tid)
    finally:
        default._responder = None
    job = task["latest_job"]
    assert job["status"] == "failed" and job["stage"] == "awaiting_provider"
    assert job["checkpoint"]["failed_step"] == "patch" and job["checkpoint"]["error_kind"] == "rate_limit"
    assert job["checkpoint"]["resumable"] is True and job["selection"] is None
    default_calls = len(default.calls)

    res = user_a.post(f"{API}/engineering-tasks/{tid}/jobs/{job['id']}/retry", json={"provider": "groq"})
    assert res.status_code == 202, res.text
    assert res.json()["selection"] == {"provider": "groq", "model": "openai/gpt-oss-20b"}
    task = wait_idle(user_a, tid)
    assert task["status"] == "awaiting_approval" and task["latest_job"]["status"] == "completed"
    assert len(default.calls) == default_calls  # the default provider was not used again
    groq = pool.built[("groq", "openai/gpt-oss-20b")]
    assert any(c.messages[0].content.startswith(PATCH_SYSTEM_INSTRUCTIONS) for c in groq.calls)
    patch = user_a.get(f"{API}/engineering-tasks/{tid}/patches/1").json()
    assert patch["generator"] == "ai" and any("groq" in n for n in patch["notes"])
    # Not auto-approved or applied: the approval gate is unchanged.
    assert task["status"] != "approved"


def test_retry_without_provider_returns_to_the_server_default(repo, pool, app, user_a):
    """Picking "Server default" sends no provider: the retry must drop the job's earlier choice, not keep it."""
    worker = app.state.engineering_worker
    worker.use_llm = True
    default = worker.provider

    def broken(request):
        if request.messages[0].content.startswith(PATCH_SYSTEM_INSTRUCTIONS):
            raise ProviderError("rate limited", kind="rate_limit", retryable=True)
        return MockProvider._default_text(request)

    pool.built[("groq", "openai/gpt-oss-20b")] = NamedMock("groq", "openai/gpt-oss-20b", broken)
    _ws, _proj, _snap, task = planned(user_a, "Back to default")
    tid = task["id"]
    res = user_a.post(f"{API}/engineering-tasks/{tid}/patches",
                      json={"plan_version": task["current_plan_version"], "provider": "groq"})
    assert res.status_code == 202, res.text
    job = wait_idle(user_a, tid)["latest_job"]
    assert job["stage"] == "awaiting_provider" and job["selection"]["provider"] == "groq"
    assert job["checkpoint"]["failed_step"] == "patch"
    default_calls = len(default.calls)

    default._responder = valid_edit
    try:
        res = user_a.post(f"{API}/engineering-tasks/{tid}/jobs/{job['id']}/retry", json={})
        assert res.status_code == 202, res.text
        # Paused at the first step: nothing completed to keep, so this is a plain re-run (no checkpoint, no resume).
        assert res.json()["selection"] is None and res.json()["checkpoint"] is None
        task = wait_idle(user_a, tid)
    finally:
        default._responder = None
    assert task["latest_job"]["status"] == "completed", task["latest_job"]
    assert len(default.calls) > default_calls  # the server default ran the retry


def test_unknown_provider_is_a_bad_request_not_a_conflict():
    with pytest.raises(ai_providers.InvalidSelection):
        ai_providers.resolve(StubPool(), "nope", None)
    with pytest.raises(ai_providers.InvalidSelection):
        ai_providers.resolve(StubPool(), "groq", "paid/model")
    with pytest.raises(ai_providers.Conflict):
        ai_providers.resolve(StubPool(), "openrouter", None)


def test_retry_after_task_edit_reruns_instead_of_resuming(repo, pool, app, user_a):
    worker = app.state.engineering_worker
    worker.use_llm = True
    default = worker.provider

    def broken(request):
        if request.messages[0].content.startswith(PATCH_SYSTEM_INSTRUCTIONS):
            raise ProviderError("timeout", kind="timeout", retryable=True)
        return MockProvider._default_text(request)

    _ws, _proj, _snap, task = planned(user_a, "Stale")
    tid = task["id"]
    default._responder = broken
    try:
        user_a.post(f"{API}/engineering-tasks/{tid}/patches", json={"plan_version": task["current_plan_version"]})
        task = wait_idle(user_a, tid)
    finally:
        default._responder = None
    job = task["latest_job"]
    assert job["checkpoint"]["resumable"] is True
    edited = user_a.patch(f"{API}/engineering-tasks/{tid}",
                          json={"description": task["description"] + " (edited)", "expected_version": task["version"]})
    assert edited.status_code == 200, edited.text
    res = user_a.post(f"{API}/engineering-tasks/{tid}/jobs/{job['id']}/retry", json={})
    if res.status_code == 202:  # the edit may have invalidated the plan; then a retry is refused instead
        assert res.json()["checkpoint"] is None
        wait_idle(user_a, tid)
    else:
        assert res.status_code == 409
