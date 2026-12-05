"""QA gap tests for workflow runs (complements test_runs.py; does not repeat it).

Covers: audit detail for run actions, persisted approval records, viewer read access, CSRF on run
mutations, concurrent approvals, retry history and retry refusals, and incremental event polling.
"""

import threading
import time

from fastapi.testclient import TestClient
from forge_control.providers import MockProvider
from sqlalchemy import text

API = "/api/v1"
TERMINAL = {"completed", "failed", "cancelled", "rejected"}


# --- local helpers (pytest uses --import-mode=importlib, so test modules can't import each other) ---

def wait_for(client, run_id, statuses, timeout=15.0):
    deadline = time.monotonic() + timeout
    run = {}
    while time.monotonic() < deadline:
        run = client.get(f"{API}/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} stuck in {run.get('status')} (wanted {statuses})")


def new_project(client, name="QA"):
    ws = client.post(f"{API}/workspaces", json={"name": f"WS {name}"}).json()
    return client.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": name}).json()


def start(client, project_id, task="Add a password reset endpoint"):
    res = client.post(f"{API}/projects/{project_id}/runs", json={"workflow_key": "feature_development", "task": task})
    assert res.status_code == 201, res.text
    return res.json()


def paused_run(client, project):
    return wait_for(client, start(client, project["id"])["id"], {"waiting_for_approval"})


def add_member(owner, project, email, role):
    res = owner.post(f"{API}/workspaces/{project['workspace_id']}/members", json={"email": email, "role": role})
    assert res.status_code in (200, 201), res.text


def user_id(client):
    return client.get(f"{API}/auth/me").json()["id"]


def architect_breaks(state):
    """Provider whose architect step returns invalid output while state['on'] is true."""
    def respond(request):
        if state["on"] and "software architect" in request.messages[0].content:
            return "this is not JSON"
        return MockProvider._default_text(request)
    return MockProvider(respond)


def failed_run(app, client, project, state):
    app.state.dispatcher.provider = architect_breaks(state)
    run = wait_for(client, start(client, project["id"])["id"], TERMINAL)
    assert run["status"] == "failed"
    return run


# --- audit ---------------------------------------------------------------------------------------

def test_retry_and_decisions_audit_actor_workspace_and_details(app, user_a, sync_engine) -> None:
    project = new_project(user_a)
    alice = user_id(user_a)
    state = {"on": True}
    run = failed_run(app, user_a, project, state)
    state["on"] = False
    assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 200
    wait_for(user_a, run["id"], {"waiting_for_approval"})
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review", "comment": "ok"}).status_code == 200

    with sync_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT action, actor_id::text, workspace_id::text, target_type, details FROM audit_logs "
            "WHERE target_id = :r ORDER BY id"), {"r": run["id"]}).all()
    by_action = {r[0]: r for r in rows}
    assert [r[0] for r in rows] == ["run.start", "run.retry", "run.approve"]
    for action, actor, workspace, target_type, _details in rows:
        assert actor == alice and workspace == project["workspace_id"] and target_type == "run", action
    assert by_action["run.retry"][4]["from_step_index"] == run["current_step_index"] == 1
    assert by_action["run.approve"][4] == {"step": "review", "comment": "ok"}


# --- approval records ------------------------------------------------------------------------------

def test_approval_and_rejection_rows_record_who_when_and_why(user_a, user_b, sync_engine) -> None:
    project = new_project(user_a)
    add_member(user_a, project, "bob@example.com", "editor")
    approved = paused_run(user_a, project)
    rejected = paused_run(user_a, project)
    assert user_b.post(f"{API}/runs/{approved['id']}/approve", json={"step_key": "review", "comment": "Ship it"}).status_code == 200
    assert user_a.post(f"{API}/runs/{rejected['id']}/reject", json={"step_key": "review", "comment": "Too risky"}).status_code == 200

    with sync_engine.connect() as conn:
        rows = {r[0]: r[1:] for r in conn.execute(text(
            "SELECT a.run_id::text, a.user_id::text, a.decision, a.comment, a.created_at, s.step_key "
            "FROM approvals a JOIN step_runs s ON s.id = a.step_run_id"
        )).all()}
    assert rows[approved["id"]][:3] == (user_id(user_b), "approved", "Ship it")
    assert rows[rejected["id"]][:3] == (user_id(user_a), "rejected", "Too risky")
    assert all(r[3] is not None and r[4] == "review" for r in rows.values())

    detail = user_a.get(f"{API}/runs/{rejected['id']}").json()
    assert detail["approvals"][0]["decision"] == "rejected" and detail["approvals"][0]["user_display_name"] == "Alice"


# --- viewer read access ----------------------------------------------------------------------------

def test_viewer_can_read_steps_events_and_history(user_a, user_b) -> None:
    project = new_project(user_a)
    run = paused_run(user_a, project)
    add_member(user_a, project, "bob@example.com", "viewer")
    assert user_b.get(f"{API}/runs/{run['id']}").json()["role"] == "viewer"
    assert user_b.get(f"{API}/runs/{run['id']}/steps/requirements").json()["status"] == "succeeded"
    assert user_b.get(f"{API}/runs/{run['id']}/events").status_code == 200
    assert [r["id"] for r in user_b.get(f"{API}/projects/{project['id']}/runs").json()] == [run["id"]]


# --- CSRF ---------------------------------------------------------------------------------------

def test_run_mutations_without_csrf_header_are_refused_and_change_nothing(app, user_a) -> None:
    project = new_project(user_a)
    run = paused_run(user_a, project)
    bare = TestClient(app)  # no X-Forge-Request default header; reuse Alice's session cookie
    bare.cookies.update(user_a.cookies)
    assert bare.get(f"{API}/runs/{run['id']}").status_code == 200  # authenticated: the 403s below are CSRF, not auth
    attempts = [
        ("approve", {"step_key": "review"}),
        ("reject", {"step_key": "review", "comment": "x"}),
        ("cancel", None),
        ("retry", None),
    ]
    for action, body in attempts:
        res = bare.post(f"{API}/runs/{run['id']}/{action}", json=body)
        assert res.status_code == 403 and res.json()["detail"] == "Missing CSRF header", action
    started = bare.post(f"{API}/projects/{project['id']}/runs", json={"workflow_key": "feature_development", "task": "x"})
    assert started.status_code == 403

    after = user_a.get(f"{API}/runs/{run['id']}").json()
    assert after["status"] == "waiting_for_approval" and after["approvals"] == []
    assert len(user_a.get(f"{API}/projects/{project['id']}/runs").json()) == 1


# --- concurrent decisions ------------------------------------------------------------------------

def test_concurrent_approvals_produce_exactly_one_decision(user_a, user_b, sync_engine) -> None:
    project = new_project(user_a)
    add_member(user_a, project, "bob@example.com", "editor")
    run = paused_run(user_a, project)
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def decide(client, action, body):
        barrier.wait()
        codes.append(client.post(f"{API}/runs/{run['id']}/{action}", json=body).status_code)

    threads = [
        threading.Thread(target=decide, args=(user_a, "approve", {"step_key": "review"})),
        threading.Thread(target=decide, args=(user_b, "reject", {"step_key": "review", "comment": "no"})),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert sorted(codes) == [200, 409]
    with sync_engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM approvals WHERE run_id = :r"), {"r": run["id"]}).scalar_one()
    assert count == 1
    final = wait_for(user_a, run["id"], TERMINAL)
    assert final["status"] in ("completed", "rejected") and len(final["approvals"]) == 1


# --- retry history and refusals ------------------------------------------------------------------

def test_retry_keeps_original_failure_in_execution_log(app, user_a) -> None:
    project = new_project(user_a)
    state = {"on": True}
    run = failed_run(app, user_a, project, state)
    first_error = run["error"]
    state["on"] = False
    user_a.post(f"{API}/runs/{run['id']}/retry")
    wait_for(user_a, run["id"], {"waiting_for_approval"})

    events = user_a.get(f"{API}/runs/{run['id']}/events").json()
    messages = [e["message"] for e in events]
    failed_at = next(i for i, m in enumerate(messages) if m.startswith("Run failed"))
    retry_at = next(i for i, m in enumerate(messages) if m.startswith("Retry requested by Alice"))
    resumed_at = next(i for i, m in enumerate(messages) if m.startswith("Run resumed at step 2"))
    assert failed_at < retry_at < resumed_at
    assert first_error in messages[failed_at]
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)


def test_retry_refused_for_rejected_cancelled_completed_and_waiting_runs(user_a) -> None:
    project = new_project(user_a)
    rejected = paused_run(user_a, project)
    user_a.post(f"{API}/runs/{rejected['id']}/reject", json={"step_key": "review", "comment": "no"})
    cancelled = paused_run(user_a, project)
    user_a.post(f"{API}/runs/{cancelled['id']}/cancel")
    waiting = paused_run(user_a, project)
    completed = paused_run(user_a, project)
    user_a.post(f"{API}/runs/{completed['id']}/approve", json={"step_key": "review"})
    completed = wait_for(user_a, completed["id"], TERMINAL)
    assert completed["status"] == "completed"

    for run in (rejected, cancelled, waiting, completed):
        res = user_a.post(f"{API}/runs/{run['id']}/retry")
        assert res.status_code == 409, (run["id"], res.text)
    assert user_a.get(f"{API}/runs/{waiting['id']}").json()["status"] == "waiting_for_approval"


# --- event polling -------------------------------------------------------------------------------

def test_event_polling_with_after_returns_only_newer_events(user_a) -> None:
    project = new_project(user_a)
    run = paused_run(user_a, project)
    first = user_a.get(f"{API}/runs/{run['id']}/events").json()
    assert first
    last_id = first[-1]["id"]
    assert user_a.get(f"{API}/runs/{run['id']}/events", params={"after": last_id}).json() == []

    user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review", "comment": "go"})
    wait_for(user_a, run["id"], TERMINAL)
    newer = user_a.get(f"{API}/runs/{run['id']}/events", params={"after": last_id}).json()
    assert newer and all(e["id"] > last_id for e in newer)
    assert any(e["message"].startswith("Approved by Alice") for e in newer)
    limited = user_a.get(f"{API}/runs/{run['id']}/events", params={"limit": 1}).json()
    assert len(limited) == 1 and limited[0]["id"] == first[0]["id"]


# --- ID manipulation, cross-project access, membership changes -----------------------------------

def test_smuggled_ids_and_status_fields_are_rejected(user_a, user_b) -> None:
    project = new_project(user_a)
    bob = user_id(user_b)
    for extra in ({"created_by": bob}, {"project_id": project["id"]}, {"status": "completed"},
                  {"provider": "anthropic"}, {"workspace_id": project["workspace_id"]}):
        res = user_a.post(f"{API}/projects/{project['id']}/runs",
                          json={"workflow_key": "feature_development", "task": "Add login", **extra})
        assert res.status_code == 422, extra
    run = paused_run(user_a, project)
    for extra in ({"user_id": bob}, {"decision": "approved"}, {"run_id": run["id"]}):
        res = user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review", **extra})
        assert res.status_code == 422, extra
    detail = user_a.get(f"{API}/runs/{run['id']}").json()
    assert detail["status"] == "waiting_for_approval" and detail["approvals"] == []
    assert len(user_a.get(f"{API}/projects/{project['id']}/runs").json()) == 1


def test_role_is_per_workspace_not_global(user_a, user_b) -> None:
    """Bob edits his own workspace but is only a viewer in Alice's: he cannot act on her runs."""
    alice_project = new_project(user_a, "AliceP")
    bob_project = new_project(user_b, "BobP")
    add_member(user_a, alice_project, "bob@example.com", "viewer")
    alice_run = paused_run(user_a, alice_project)
    bob_run = paused_run(user_b, bob_project)

    assert user_b.post(f"{API}/runs/{alice_run['id']}/approve", json={"step_key": "review"}).status_code == 403
    assert user_b.post(f"{API}/runs/{alice_run['id']}/cancel").status_code == 403
    assert user_b.post(f"{API}/projects/{alice_project['id']}/runs",
                       json={"workflow_key": "feature_development", "task": "x" * 5}).status_code == 403
    assert user_b.post(f"{API}/runs/{bob_run['id']}/approve", json={"step_key": "review"}).status_code == 200
    # Alice was never added to Bob's workspace.
    assert user_a.get(f"{API}/runs/{bob_run['id']}").status_code == 404
    assert user_a.get(f"{API}/runs/{alice_run['id']}").json()["status"] == "waiting_for_approval"


def test_project_run_lists_never_mix_projects(user_a) -> None:
    p1 = new_project(user_a, "One")
    ws_id = p1["workspace_id"]
    p2 = user_a.post(f"{API}/workspaces/{ws_id}/projects", json={"name": "Two"}).json()
    r1 = paused_run(user_a, p1)
    r2 = paused_run(user_a, p2)
    assert [r["id"] for r in user_a.get(f"{API}/projects/{p1['id']}/runs").json()] == [r1["id"]]
    assert [r["id"] for r in user_a.get(f"{API}/projects/{p2['id']}/runs").json()] == [r2["id"]]
    assert user_a.get(f"{API}/runs/{r1['id']}").json()["project_id"] == p1["id"]


def test_removed_member_loses_access_and_cannot_decide(user_a, user_b) -> None:
    project = new_project(user_a)
    add_member(user_a, project, "bob@example.com", "editor")
    run = paused_run(user_a, project)
    assert user_b.get(f"{API}/runs/{run['id']}").status_code == 200

    res = user_a.delete(f"{API}/workspaces/{project['workspace_id']}/members/{user_id(user_b)}")
    assert res.status_code == 204
    assert user_b.get(f"{API}/runs/{run['id']}").status_code == 404
    assert user_b.get(f"{API}/runs/{run['id']}/events").status_code == 404
    assert user_b.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 404
    assert user_b.post(f"{API}/runs/{run['id']}/cancel").status_code == 404
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "waiting_for_approval"


def test_unauthenticated_requests_are_refused(app, user_a) -> None:
    project = new_project(user_a)
    run = paused_run(user_a, project)
    anon = TestClient(app, headers={"X-Forge-Request": "1"})
    for path in (f"/runs/{run['id']}", f"/runs/{run['id']}/events", f"/runs/{run['id']}/steps/review",
                 f"/projects/{project['id']}/runs"):
        assert anon.get(f"{API}{path}").status_code == 401, path
    for action in ("approve", "cancel", "retry"):
        assert anon.post(f"{API}/runs/{run['id']}/{action}", json={"step_key": "review"}).status_code == 401, action
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "waiting_for_approval"


def test_deleting_project_removes_its_runs_and_history(user_a, sync_engine) -> None:
    project = new_project(user_a, "Doomed")
    run = paused_run(user_a, project)
    res = user_a.delete(f"{API}/projects/{project['id']}", params={"confirm": "Doomed"})
    assert res.status_code == 204
    assert user_a.get(f"{API}/runs/{run['id']}").status_code == 404
    with sync_engine.connect() as conn:
        for table in ("workflow_runs", "step_runs", "run_events"):
            column = "id" if table == "workflow_runs" else "run_id"
            n = conn.execute(text(f"SELECT count(*) FROM {table} WHERE {column} = :r"), {"r": run["id"]}).scalar_one()
            assert n == 0, table


# --- round 2: secrets, query bounds, malformed identifiers ---------------------------------------

def test_provider_and_jev_secrets_never_appear_in_api_responses(test_db_url, clean_db) -> None:
    """Configured keys stay server-side: platform, catalog, health and profile responses never echo them.

    No run is started here, so the real Anthropic adapter selected by the key is never called.
    """
    from app.core.config import Settings
    from app.main import create_app

    llm_key, jev_key = "sk-ant-qa-canary-7f3a9c", "jev-qa-canary-51d2e8"
    settings = Settings(_env_file=None, env="test", database_url=test_db_url, llm_provider="anthropic",
                        llm_api_key=llm_key, decision_engine="jev", jev_base_url="https://jev.invalid",
                        jev_api_key=jev_key)
    assert llm_key not in repr(settings) and jev_key not in repr(settings)
    with TestClient(create_app(settings), headers={"X-Forge-Request": "1"}) as c:
        assert c.post(f"{API}/auth/register", json={"email": "canary@example.com", "password": "correct-horse-battery",
                                                     "display_name": "Canary"}).status_code == 201
        bodies = [c.get(f"{API}{path}").text for path in ("/platform", "/workflows", "/agents", "/health", "/auth/me")]
    for body in bodies:
        assert llm_key not in body and jev_key not in body


def test_event_query_bounds_are_validated(user_a) -> None:
    run = paused_run(user_a, new_project(user_a))
    url = f"{API}/runs/{run['id']}/events"
    for params in ({"limit": 0}, {"limit": 501}, {"after": -1}, {"after": "x"}):
        assert user_a.get(url, params=params).status_code == 422, params
    assert len(user_a.get(url, params={"limit": 500}).json()) >= 1


def test_malformed_ids_and_unknown_steps(user_a) -> None:
    run = paused_run(user_a, new_project(user_a))
    for path in ("/runs/not-a-uuid", "/runs/not-a-uuid/events", "/projects/not-a-uuid/runs"):
        assert user_a.get(f"{API}{path}").status_code == 422, path
    assert user_a.post(f"{API}/runs/not-a-uuid/approve", json={"step_key": "review"}).status_code == 422
    assert user_a.get(f"{API}/runs/{run['id']}/steps/no_such_step").status_code == 404
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "no_such_step"}).status_code == 409
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "waiting_for_approval"
