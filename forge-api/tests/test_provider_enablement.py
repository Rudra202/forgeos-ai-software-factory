"""Groq-only mode (FORGE_AI_ENABLED_PROVIDERS, default ["groq"]): disabled providers are hidden from the provider list,
refused with a clear 422 on every selection path (App Builder create/rebuild, engineering plan/patch/retry, connection
test), never re-routed to Groq, and never receive a credential."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services import ai_providers
from test_ai_providers_api import StubPool
from test_appbuilder_agent_api import agent, workspace  # noqa: F401
from test_engineering_api import API, planned, repo, settings, wait_idle  # noqa: F401

DISABLED = ("gemini", "openrouter")


@pytest.fixture
def groq_only(app):
    stub = StubPool()
    pool = ai_providers.EnabledPool(stub, ("groq",))
    app.state.provider_pool = pool
    for worker in (app.state.appbuilder_worker, app.state.engineering_worker):
        if worker is not None:
            worker.pool = pool
    return stub


# --- configuration --------------------------------------------------------------------------------------------------

def test_default_is_groq_only_and_disabled_providers_get_no_key() -> None:
    s = Settings(_env_file=None, groq_api_key="gsk_" + "g" * 40, gemini_api_key="AIza" + "m" * 35,
                 openrouter_api_key="sk-or-v1-" + "r" * 40)
    assert s.ai_enabled_providers == ("groq",)
    creds = s.provider_credentials()
    assert creds["groq"] and creds["gemini"] is None and creds["openrouter"] is None


def test_reactivation_is_one_setting() -> None:
    s = Settings(_env_file=None, ai_enabled_providers=(" Groq ", "openrouter"), openrouter_api_key="sk-or-v1-" + "r" * 40)
    assert s.ai_enabled_providers == ("groq", "openrouter") and s.provider_credentials()["openrouter"]


@pytest.mark.parametrize("bad", [{"ai_enabled_providers": ("groq", "anthropic")},
                                 {"llm_provider": "openrouter", "llm_model": "google/gemma-4-31b-it:free"}])
def test_unknown_provider_or_disabled_default_is_refused_at_startup(bad) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **bad)


def test_disabled_provider_is_refused_by_the_pool_not_rerouted() -> None:
    stub = StubPool()
    pool = ai_providers.EnabledPool(stub, ("groq",))
    assert [i.key for i in pool.available()] == ["groq"] and pool.disabled == DISABLED
    for key in DISABLED:
        with pytest.raises(ai_providers.ProviderDisabled, match="disabled on this server"):
            pool.get(key)
        with pytest.raises(ai_providers.ProviderDisabled):
            pool.test_connection(key)
    assert stub.built == {} and stub.tests == []  # nothing was built or contacted, and nothing fell back to Groq


# --- API ------------------------------------------------------------------------------------------------------------

def test_provider_list_shows_only_groq(groq_only, user_a) -> None:
    res = user_a.get(f"{API}/ai/providers")
    assert res.status_code == 200, res.text
    assert [p["key"] for p in res.json()["providers"]] == ["groq"]
    assert not any(name in res.text.lower() for name in DISABLED)


@pytest.mark.parametrize("key", DISABLED)
def test_connection_test_for_a_disabled_provider_is_422(groq_only, user_a, key) -> None:
    res = user_a.post(f"{API}/ai/providers/{key}/test", json={})
    assert res.status_code == 422 and "disabled on this server" in res.text
    assert groq_only.tests == []


@pytest.mark.parametrize("key", DISABLED)
def test_app_builder_refuses_disabled_providers(groq_only, agent, user_a, key) -> None:  # noqa: F811
    ws = workspace(user_a)
    body = {"workspace_id": ws["id"], "name": "Todo", "prompt": "A todo list app with filters", "provider": key}
    res = user_a.post(f"{API}/app-builder/apps", json=body)
    assert res.status_code == 422 and "disabled on this server" in res.text
    assert groq_only.built == {}


@pytest.mark.parametrize("key", DISABLED)
def test_engineering_refuses_disabled_providers(repo, groq_only, user_a, key) -> None:  # noqa: F811
    _ws, _proj, _snap, task = planned(user_a, f"Off-{key}")
    res = user_a.post(f"{API}/engineering-tasks/{task['id']}/patches",
                      json={"plan_version": task["current_plan_version"], "provider": key})
    assert res.status_code == 422 and "disabled on this server" in res.text
    res = user_a.post(f"{API}/engineering-tasks/{task['id']}/plans", json={"provider": key})
    assert res.status_code == 422
    assert groq_only.built == {}


def test_groq_selection_still_works(repo, groq_only, user_a) -> None:  # noqa: F811
    _ws, _proj, _snap, task = planned(user_a, "GroqOn")
    res = user_a.post(f"{API}/engineering-tasks/{task['id']}/patches",
                      json={"plan_version": task["current_plan_version"], "provider": "groq"})
    assert res.status_code == 202, res.text
    wait_idle(user_a, task["id"])
    assert ("groq", "openai/gpt-oss-20b") in groq_only.built
