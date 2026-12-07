"""Cross-project run feed (GET /runs) and agent activity (GET /agents/activity): real data, membership-scoped.

Runs execute on the real dispatcher with the labelled mock provider (no model calls, nothing executed).
"""

from __future__ import annotations

import time

API = "/api/v1"


def wait_for(client, run_id, statuses, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"{API}/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} stuck (wanted {statuses})")


def project_for(client, name):
    ws = client.post(f"{API}/workspaces", json={"name": f"WS {name}"}).json()
    return ws, client.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": name}).json()


def start(client, project_id, workflow="feature_development"):
    res = client.post(f"{API}/projects/{project_id}/runs", json={"workflow_key": workflow, "task": "Add a reset endpoint"})
    assert res.status_code == 201, res.text
    return res.json()


def test_requires_authentication(make_client):
    anon = make_client()
    assert anon.get(f"{API}/runs").status_code == 401
    assert anon.get(f"{API}/agents/activity").status_code == 401


def test_run_feed_is_membership_scoped_with_current_step_and_filters(user_a, user_b):
    ws_a, proj_a = project_for(user_a, "Alpha")
    _ws_b, proj_b = project_for(user_b, "Bravo")
    run_a = wait_for(user_a, start(user_a, proj_a["id"])["id"], {"waiting_for_approval"})
    run_b = wait_for(user_b, start(user_b, proj_b["id"])["id"], {"waiting_for_approval"})

    feed_a = user_a.get(f"{API}/runs").json()
    assert [r["id"] for r in feed_a] == [run_a["id"]]  # never another workspace's run
    item = feed_a[0]
    assert item["project_name"] == "Alpha" and item["workspace_id"] == ws_a["id"] and item["workspace_name"] == "WS Alpha"
    step = item["current_step"]
    awaiting = next(s for s in run_a["steps"] if s["status"] == "awaiting_approval")
    assert step == {"step_key": awaiting["step_key"], "title": awaiting["title"], "agent_key": awaiting["agent_key"],
                    "status": "awaiting_approval"}
    assert [r["id"] for r in user_b.get(f"{API}/runs").json()] == [run_b["id"]]

    assert [r["id"] for r in user_a.get(f"{API}/runs", params={"status": "waiting_for_approval"}).json()] == [run_a["id"]]
    assert user_a.get(f"{API}/runs", params={"status": "completed,failed"}).json() == []
    assert user_a.get(f"{API}/runs", params={"status": "bogus"}).status_code == 422
    assert user_a.get(f"{API}/runs", params={"limit": 0}).status_code == 422
    assert user_a.get(f"{API}/runs", params={"limit": 101}).status_code == 422
    # A cursor from another workspace is not discoverable.
    assert user_a.get(f"{API}/runs", params={"before": run_b["id"]}).status_code == 404

    # Membership grants visibility; finished runs have no current step.
    assert user_b.post(f"{API}/workspaces/{ws_a['id']}/members", json={"email": "bob@example.com", "role": "viewer"}).status_code == 404
    assert user_a.post(f"{API}/workspaces/{ws_a['id']}/members", json={"email": "bob@example.com", "role": "viewer"}).status_code == 201
    assert {r["id"] for r in user_b.get(f"{API}/runs").json()} == {run_a["id"], run_b["id"]}
    assert user_a.post(f"{API}/runs/{run_a['id']}/cancel").status_code == 200
    wait_for(user_a, run_a["id"], {"cancelled"})
    cancelled = user_a.get(f"{API}/runs").json()[0]
    assert cancelled["status"] == "cancelled" and cancelled["current_step"] is None


def test_run_feed_keyset_paging(user_a):
    _ws, proj = project_for(user_a, "Paging")
    ids = []
    for _ in range(3):
        run = start(user_a, proj["id"], workflow="security_review")
        ids.append(run["id"])
        wait_for(user_a, run["id"], {"waiting_for_approval", "completed", "failed"})
    first = user_a.get(f"{API}/runs", params={"limit": 2}).json()
    assert [r["id"] for r in first] == ids[::-1][:2]
    rest = user_a.get(f"{API}/runs", params={"limit": 2, "before": first[-1]["id"]}).json()
    assert [r["id"] for r in rest] == [ids[0]]


def test_agent_activity_lists_every_agent_and_only_real_workflow_activity(user_a, user_b):
    agents = [a["key"] for a in user_a.get(f"{API}/agents").json()]
    empty = user_a.get(f"{API}/agents/activity").json()
    assert empty["source"] == "workflow_runs" and empty["window_days"] == 7
    assert [a["agent_key"] for a in empty["agents"]] == agents and len(agents) == 20
    assert all(a["active"] == [] and a["counts"] == {} and a["last_activity_at"] is None for a in empty["agents"])

    _ws, proj = project_for(user_a, "Act")
    run = wait_for(user_a, start(user_a, proj["id"])["id"], {"waiting_for_approval"})
    awaiting = next(s for s in run["steps"] if s["status"] == "awaiting_approval")
    finished = [s for s in run["steps"] if s["status"] == "succeeded"]
    act = {a["agent_key"]: a for a in user_a.get(f"{API}/agents/activity").json()["agents"]}
    live = act[awaiting["agent_key"]]["active"]
    assert len(live) == 1 and live[0]["run_id"] == run["id"] and live[0]["status"] == "awaiting_approval"
    assert live[0]["project_name"] == "Act" and live[0]["workflow_key"] == "feature_development"
    for s in finished:
        assert act[s["agent_key"]]["counts"].get("succeeded", 0) >= 1 and act[s["agent_key"]]["last_activity_at"]
    # Pending steps are never counted as activity.
    pending = [s for s in run["steps"] if s["status"] == "pending"]
    for s in pending:
        if s["agent_key"] not in {f["agent_key"] for f in finished} | {awaiting["agent_key"]}:
            assert act[s["agent_key"]]["counts"] == {} and act[s["agent_key"]]["active"] == []

    # Another workspace sees none of it.
    other = user_b.get(f"{API}/agents/activity").json()
    assert all(a["active"] == [] and a["counts"] == {} for a in other["agents"])
    assert user_a.get(f"{API}/agents/activity", params={"days": 0}).status_code == 422
    assert user_a.get(f"{API}/agents/activity", params={"days": 31}).status_code == 422
