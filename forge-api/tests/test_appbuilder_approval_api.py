"""App Builder approval (sign-off) and free-tier provider failure hints.

Approval is append-only audit rows (no migration): editors decide, viewers/non-members cannot, only succeeded versions
qualify, ``expected`` guards concurrent decisions, and approving never queues, runs or previews anything.
"""

from __future__ import annotations

import pytest
from forge_control.providers import ProviderError
from test_appbuilder_agent_api import API, FakeAgent, add_member, agent, create, wait, workspace  # noqa: F401


def approve(client, pid, v, **body):
    return client.post(f"{API}/projects/{pid}/app/versions/{v}/approval", json={"decision": "approved", **body})


def built(agent, client, **fake):
    agent(FakeAgent(**fake))
    ws = workspace(client)
    pid = create(client, ws["id"]).json()["project"]["id"]
    wait(client, pid)
    return ws, pid


def test_version_starts_pending_and_editor_can_approve(agent, user_a):
    _, pid = built(agent, user_a)
    v = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert v["approval"] == {"version": 1, "decision": "pending", "note": None, "by": None, "at": None}

    res = approve(user_a, pid, 1, note="  Looks good  ", expected="pending")
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["decision"] == "approved" and out["note"] == "Looks good" and out["by"] == "Alice" and out["at"]
    assert user_a.get(f"{API}/projects/{pid}/app/versions/1").json()["approval"]["decision"] == "approved"

    # Decisions are append-only: a later request for changes supersedes the approval.
    res = user_a.post(f"{API}/projects/{pid}/app/versions/1/approval",
                      json={"decision": "changes_requested", "note": "Add filters"})
    assert res.status_code == 200 and res.json()["decision"] == "changes_requested"

    # Approval is sign-off only: no new version is queued and nothing is previewed.
    app = user_a.get(f"{API}/projects/{pid}/app").json()
    assert len(app["versions"]) == 1 and app["active_version"] is None
    assert user_a.get(f"{API}/projects/{pid}/app/preview").json() is None


def test_stale_expected_decision_conflicts(agent, user_a):
    _, pid = built(agent, user_a)
    assert approve(user_a, pid, 1).status_code == 200
    res = approve(user_a, pid, 1, expected="pending")
    assert res.status_code == 409


def test_viewer_and_outsider_cannot_approve(agent, user_a, user_b):
    ws, pid = built(agent, user_a)
    assert approve(user_b, pid, 1).status_code == 404  # not a member: no existence leak
    add_member(user_a, ws["id"])  # bob as viewer
    assert approve(user_b, pid, 1).status_code == 403
    assert user_b.get(f"{API}/projects/{pid}/app/versions/1").json()["approval"]["decision"] == "pending"


def test_only_succeeded_versions_can_be_approved(agent, user_a):
    _, pid = built(agent, user_a, fail=ProviderError("boom", kind="server"))
    assert approve(user_a, pid, 1).status_code == 409
    assert approve(user_a, pid, 99).status_code == 404
    bad = user_a.post(f"{API}/projects/{pid}/app/versions/1/approval", json={"decision": "deploy"})
    assert bad.status_code == 422


@pytest.mark.parametrize("kind", ["truncated", "too_large", "rate_limit"])
def test_free_tier_failures_carry_an_actionable_hint(agent, user_a, kind):
    _, pid = built(agent, user_a, fail=ProviderError("free model failure", kind=kind))
    err = user_a.get(f"{API}/projects/{pid}/app").json()["versions"][0]["error"]
    assert f"({kind})" in err and "smaller" in err
    if kind != "truncated":
        assert "Free-tier" in err and "disable AI review" in err


@pytest.mark.parametrize(("kind", "phrase"), [
    ("permission", "paid usage is blocked"),
    ("unavailable", "temporarily unavailable"),
    ("server", "server error"),
    ("invalid_output", "not a valid project"),
    ("refusal", "declined this request"),
    ("paid_blocked", "could not be confirmed as free"),
    ("not_found", "not available from this provider"),
])
def test_every_provider_failure_kind_has_a_short_safe_hint(agent, user_a, kind, phrase):
    _, pid = built(agent, user_a, fail=ProviderError("provider said no", kind=kind))
    err = user_a.get(f"{API}/projects/{pid}/app").json()["versions"][0]["error"]
    assert f"({kind})" in err and phrase in err and len(err) <= 500
    assert "FORGE_LLM_API_KEY=" not in err and "sk-" not in err
