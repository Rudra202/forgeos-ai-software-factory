"""Phase 3.1 workflow hardening: quotas, fair scheduling, archiving, cancellation, retry and event limits,
recovery, and the full run state-transition matrix."""

import threading
import time
from contextlib import contextmanager

import pytest
from forge_control.providers import MockProvider
from forge_control.workflows import StepDef, WorkflowDefinition
from sqlalchemy import text

from api_helpers import PASSWORD
from test_runs import API, TERMINAL, project_for, set_provider, start, wait_for


def _status(client, run_id) -> str:
    return client.get(f"{API}/runs/{run_id}").json()["status"]


@contextmanager
def held(app, match: str | None = None):
    """Agents whose prompt contains ``match`` (all agents if None) block until the context exits."""
    gate, entered = threading.Event(), threading.Event()

    def respond(request):
        if match is None or match in request.messages[-1].content:
            entered.set()
            gate.wait(20)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(respond))
    try:
        yield entered
    finally:
        gate.set()


def _post_start(client, project_id, task="Add a password reset endpoint", workflow="feature_development"):
    return client.post(f"{API}/projects/{project_id}/runs", json={"workflow_key": workflow, "task": task})


def _events(client, run_id) -> list[str]:
    return [e["message"] for e in client.get(f"{API}/runs/{run_id}/events", params={"limit": 500}).json()]


def _wait_until(predicate, timeout=15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached")


# --- quotas ------------------------------------------------------------------------------------

def test_per_user_quota_spans_projects_and_workspaces(app, user_a) -> None:
    app.state.settings.max_active_runs_per_user = 2
    p1, p2, p3 = project_for(user_a, "U1"), project_for(user_a, "U2"), project_for(user_a, "U3")
    with held(app):
        start(user_a, p1["id"])
        start(user_a, p2["id"])
        res = _post_start(user_a, p3["id"])
        assert res.status_code == 429 and "creator already has 2" in res.json()["detail"]
        assert res.headers["Retry-After"] == "30"


def test_per_workspace_quota(app, user_a) -> None:
    app.state.settings.max_active_runs_per_workspace = 2
    ws = user_a.post(f"{API}/workspaces", json={"name": "Shared"}).json()
    projects = [user_a.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": f"P{i}"}).json() for i in range(3)]
    other = project_for(user_a, "Elsewhere")
    with held(app):
        start(user_a, projects[0]["id"])
        start(user_a, projects[1]["id"])
        res = _post_start(user_a, projects[2]["id"])
        assert res.status_code == 429 and "workspace already has 2" in res.json()["detail"]
        assert _post_start(user_a, other["id"]).status_code == 201  # another workspace still has room


def test_global_quota_across_users(app, user_a, user_b) -> None:
    app.state.settings.max_active_runs_global = 2
    pa, pb = project_for(user_a, "GA"), project_for(user_b, "GB")
    with held(app):
        start(user_a, pa["id"])
        start(user_a, pa["id"])
        res = _post_start(user_b, pb["id"])
        assert res.status_code == 429 and "limit of 2 active workflow runs" in res.json()["detail"]


def test_simultaneous_starts_cannot_bypass_quotas(app, user_a, sync_engine) -> None:
    app.state.settings.max_active_runs_global = 3
    projects = [project_for(user_a, f"Race{i}") for i in range(8)]
    barrier, codes, errors = threading.Barrier(8), [], []
    with held(app):
        def attempt(project_id):
            try:
                barrier.wait(10)
                codes.append(_post_start(user_a, project_id).status_code)
            except Exception as exc:  # noqa: BLE001 - surfaced below
                errors.append(repr(exc))

        threads = [threading.Thread(target=attempt, args=(p["id"],)) for p in projects]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        with sync_engine.connect() as conn:
            active = conn.execute(text("SELECT count(*) FROM workflow_runs WHERE status IN ('queued', 'running')"))
            assert active.scalar_one() == 3
    assert not errors, errors
    assert sorted(codes) == [201] * 3 + [429] * 5


def test_approval_cannot_bypass_workspace_or_global_quota(app, user_a) -> None:
    app.state.dispatcher.registries.workflows.register("mid_gate", WorkflowDefinition(
        key="mid_gate", name="Mid gate", description="Approval before the last step",
        steps=(StepDef(key="requirements", agent_key="project_manager", title="Req", requires_approval=True),
               StepDef(key="architecture", agent_key="architect", title="Arch"))))
    project, other = project_for(user_a, "Q1"), project_for(user_a, "Q2")
    paused = wait_for(user_a, start(user_a, project["id"], workflow="mid_gate")["id"], {"waiting_for_approval"})
    app.state.settings.max_active_runs_global = 1
    with held(app):
        start(user_a, other["id"])  # occupies the single global slot
        res = user_a.post(f"{API}/runs/{paused['id']}/approve", json={"step_key": "requirements"})
        assert res.status_code == 429 and "limit of 1" in res.json()["detail"]
        assert _status(user_a, paused["id"]) == "waiting_for_approval"
        assert user_a.get(f"{API}/runs/{paused['id']}").json()["approvals"] == []


def test_spend_guard_interface_can_refuse_admission(app, user_a, monkeypatch) -> None:
    from app.core.errors import TooManyRequests
    from app.services import run_quotas

    class Budget:
        async def check(self, db, admission):
            raise TooManyRequests("Spend limit reached", retry_after=60)

    real_admit = run_quotas.admit
    monkeypatch.setattr(run_quotas, "admit", lambda db, admission, settings: real_admit(db, admission, settings, Budget()))
    res = _post_start(user_a, project_for(user_a, "Budget")["id"])
    assert res.status_code == 429 and res.json()["detail"] == "Spend limit reached"


# --- fair scheduling ---------------------------------------------------------------------------

def test_one_workspace_cannot_occupy_every_worker(app, user_a, user_b) -> None:
    assert app.state.dispatcher.workers == 2 and app.state.dispatcher.max_running_per_workspace == 1
    pa, pb = project_for(user_a, "Busy"), project_for(user_b, "Waiting")
    with held(app, match="Hog") as entered:
        a1 = start(user_a, pa["id"], task="Hog task one")
        a2 = start(user_a, pa["id"], task="Hog task two")
        assert entered.wait(10)
        b1 = start(user_b, pb["id"], task="Small fix")
        # B gets the second worker although A queued first; A's second run waits for A's first.
        assert wait_for(user_b, b1["id"], {"waiting_for_approval"})["status"] == "waiting_for_approval"
        assert _status(user_a, a2["id"]) == "queued" and _status(user_a, a1["id"]) == "running"
    wait_for(user_a, a2["id"], {"waiting_for_approval"})


def test_least_loaded_workspace_is_scheduled_first(app, user_a, user_b) -> None:
    app.state.dispatcher.max_running_per_workspace = 2
    pa, pb = project_for(user_a, "Heavy"), project_for(user_b, "Light")
    gates = {name: threading.Event() for name in ("first", "second")}
    entered = {name: threading.Event() for name in gates}

    def respond(request):
        for name, gate in gates.items():
            if f"Heavy {name}" in request.messages[-1].content:
                entered[name].set()
                gate.wait(20)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(respond))
    try:
        start(user_a, pa["id"], task="Heavy first")
        start(user_a, pa["id"], task="Heavy second")
        assert entered["first"].wait(10) and entered["second"].wait(10)  # both workers busy with A
        a3 = start(user_a, pa["id"], task="Heavy third")  # queued first...
        b1 = start(user_b, pb["id"], task="Light only")  # ...but B has nothing running
        gates["first"].set()  # one worker frees up
        done = wait_for(user_b, b1["id"], {"waiting_for_approval"})
        a3_now = user_a.get(f"{API}/runs/{a3['id']}").json()
        assert a3_now["started_at"] is None or a3_now["started_at"] > done["started_at"]
    finally:
        for gate in gates.values():
            gate.set()
    wait_for(user_a, a3["id"], {"waiting_for_approval"})


# --- archiving ---------------------------------------------------------------------------------

def test_archiving_cancels_queued_and_stops_running_runs(app, user_a) -> None:
    project = project_for(user_a, "Archive me")
    with held(app) as entered:
        running = start(user_a, project["id"], task="Running when archived")
        assert entered.wait(10)
        queued = start(user_a, project["id"], task="Queued when archived")  # workspace cap 1: stays queued
        assert _status(user_a, queued["id"]) == "queued"
        res = user_a.patch(f"{API}/projects/{project['id']}", json={"status": "archived"})
        assert res.status_code == 200 and res.json()["status"] == "archived"
        q = user_a.get(f"{API}/runs/{queued['id']}").json()
        assert q["status"] == "cancelled" and "archived" in q["error"]
        assert all(s["status"] == "cancelled" for s in q["steps"])
        assert user_a.get(f"{API}/runs/{running['id']}").json()["cancel_requested"] is True
    final = wait_for(user_a, running["id"], TERMINAL)
    assert final["status"] == "cancelled"  # stopped before its next step
    assert any("archived" in m for m in _events(user_a, running["id"]))
    # Archived projects start nothing new.
    assert _post_start(user_a, project["id"]).status_code == 409


def test_archiving_keeps_paused_runs_for_a_human_decision(user_a) -> None:
    project = project_for(user_a, "Paused archive")
    run = wait_for(user_a, start(user_a, project["id"])["id"], {"waiting_for_approval"})
    user_a.patch(f"{API}/projects/{project['id']}", json={"status": "archived"})
    assert _status(user_a, run["id"]) == "waiting_for_approval"
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 409
    assert user_a.post(f"{API}/runs/{run['id']}/reject", json={"step_key": "review", "comment": "Archived"}).status_code == 200


def test_scheduler_never_starts_queued_runs_of_archived_projects(app, user_a, sync_engine) -> None:
    project = project_for(user_a, "Bypass")
    with held(app) as entered:
        start(user_a, project["id"], task="Occupies the workspace slot")
        assert entered.wait(10)
        queued = start(user_a, project["id"], task="Must never run")
        with sync_engine.begin() as conn:  # archived behind the API's back: the scheduler must still refuse
            conn.execute(text("UPDATE projects SET status='archived' WHERE id = :p"), {"p": project["id"]})
    time.sleep(1.5)
    assert _status(user_a, queued["id"]) == "queued"
    assert user_a.get(f"{API}/runs/{queued['id']}").json()["started_at"] is None


# --- cancellation ------------------------------------------------------------------------------

def _register_final_step_flow(app) -> None:
    app.state.dispatcher.registries.workflows.register("final_step", WorkflowDefinition(
        key="final_step", name="Final step", description="No approval at the end",
        steps=(StepDef(key="requirements", agent_key="project_manager", title="Req"),
               StepDef(key="architecture", agent_key="architect", title="Arch"))))


def test_cancel_during_final_step_is_not_lost(app, user_a) -> None:
    _register_final_step_flow(app)
    project = project_for(user_a, "Final cancel")
    with held(app, match="Output of step 'requirements'") as entered:  # only the final step blocks
        run = start(user_a, project["id"], workflow="final_step")
        assert entered.wait(10)
        res = user_a.post(f"{API}/runs/{run['id']}/cancel")
        assert res.status_code == 200 and res.json()["cancel_requested"] is True
    final = wait_for(user_a, run["id"], TERMINAL)
    assert final["status"] == "cancelled"
    steps = {s["step_key"]: s["status"] for s in final["steps"]}
    assert steps == {"requirements": "succeeded", "architecture": "succeeded"}  # outputs kept


def test_finishing_is_conditional_on_cancel_request(app, user_a, sync_engine) -> None:
    """Backstop below the engine: a cancel that lands after the engine's last check still wins."""
    _register_final_step_flow(app)
    project = project_for(user_a, "Backstop")
    run = wait_for(user_a, start(user_a, project["id"], workflow="final_step")["id"], TERMINAL)
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE workflow_runs SET status='running', cancel_requested=true WHERE id = :r"),
                     {"r": run["id"]})
    import uuid
    final, requested = app.state.dispatcher._finish(uuid.UUID(run["id"]), "completed", index=2)
    assert (final, requested) == ("cancelled", True)


def test_cancel_is_idempotent(app, user_a, sync_engine) -> None:
    project = project_for(user_a, "Twice")
    with held(app) as entered:
        run = start(user_a, project["id"])
        assert entered.wait(10)
        first = user_a.post(f"{API}/runs/{run['id']}/cancel")
        second = user_a.post(f"{API}/runs/{run['id']}/cancel")
        assert first.status_code == second.status_code == 200
        assert second.json()["cancel_requested"] is True
    assert wait_for(user_a, run["id"], TERMINAL)["status"] == "cancelled"
    assert sum(m.startswith("Cancellation requested") for m in _events(user_a, run["id"])) == 1
    with sync_engine.connect() as conn:
        audits = conn.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'run.cancel'")).scalar_one()
    assert audits == 1
    # Finished: further cancels change nothing.
    assert user_a.post(f"{API}/runs/{run['id']}/cancel").status_code == 409


# --- retry limit and event growth --------------------------------------------------------------

def _failing_architect(app) -> None:
    set_provider(app, MockProvider(lambda r: "not JSON" if "software architect" in r.messages[0].content
                                   else MockProvider._default_text(r)))


def test_retry_limit_is_enforced(app, user_a) -> None:
    app.state.settings.max_run_retries = 2
    _failing_architect(app)
    run = wait_for(user_a, start(user_a, project_for(user_a, "Retries")["id"])["id"], TERMINAL)
    assert run["status"] == "failed" and run["retry_limit"] == 2
    for expected in (1, 2):
        assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 200
        run = wait_for(user_a, run["id"], TERMINAL)
        assert run["status"] == "failed" and run["retry_count"] == expected
    res = user_a.post(f"{API}/runs/{run['id']}/retry")
    assert res.status_code == 409 and "Retry limit reached (2)" in res.json()["detail"]
    assert _status(user_a, run["id"]) == "failed"


def test_retry_is_idempotent_under_double_submit(app, user_a) -> None:
    _failing_architect(app)
    run = wait_for(user_a, start(user_a, project_for(user_a, "Double")["id"])["id"], TERMINAL)
    with held(app):
        assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 200
        assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 409  # already queued/running
        assert user_a.get(f"{API}/runs/{run['id']}").json()["retry_count"] == 1


def test_event_log_is_capped_per_run_across_retries(app, user_a) -> None:
    cap = 12
    app.state.dispatcher.max_events_per_run = cap
    _failing_architect(app)
    run = wait_for(user_a, start(user_a, project_for(user_a, "Chatty")["id"])["id"], TERMINAL)
    for _ in range(3):
        user_a.post(f"{API}/runs/{run['id']}/retry")
        run = wait_for(user_a, run["id"], TERMINAL)
    messages = _events(user_a, run["id"])
    assert any(m.startswith(f"Event limit ({cap})") for m in messages)
    # Bounded: the cap, plus (per execution) one suppression notice and two lifecycle events, plus the
    # API's "Retry requested" events. Uncapped, these four executions log about 33 events.
    assert len(messages) <= cap + 2 + 3 * 4
    assert messages[-1].startswith("Run failed")  # lifecycle events are never dropped


# --- recovery ----------------------------------------------------------------------------------

def test_recovery_honours_pending_cancellation(app, user_a, sync_engine) -> None:
    run = wait_for(user_a, start(user_a, project_for(user_a, "Crash")["id"])["id"], {"waiting_for_approval"})
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE workflow_runs SET status='running', cancel_requested=true WHERE id = :r"),
                     {"r": run["id"]})
        conn.execute(text("UPDATE step_runs SET status='running' WHERE run_id = :r AND step_key='review'"),
                     {"r": run["id"]})
    report = app.state.dispatcher.recover()
    assert report["interrupted"] == [run["id"]]
    after = user_a.get(f"{API}/runs/{run['id']}").json()
    assert after["status"] == "cancelled" and after["error"].startswith("Cancelled: the API stopped")
    assert {s["step_key"]: s["status"] for s in after["steps"]}["review"] == "interrupted"
    assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 409  # a cancelled run is not retried


def test_queued_runs_survive_a_restart_and_complete(app, user_a, settings) -> None:
    from fastapi.testclient import TestClient

    from api_helpers import CSRF
    from app.main import create_app

    project = project_for(user_a, "Restart")
    app.state.dispatcher.max_running_per_workspace = 0  # neither instance claims while the first is "up"
    app2 = create_app(settings)
    app2.state.dispatcher.max_running_per_workspace = 0
    with TestClient(app2, headers=CSRF) as c:
        assert c.post(f"{API}/auth/login", json={"email": "alice@example.com", "password": PASSWORD}).status_code == 200
        run = start(c, project["id"], task="Queued across a restart")
        time.sleep(0.5)
        assert _status(c, run["id"]) == "queued"
    # That instance stopped with the run still queued; the other one picks it up from the database queue.
    app.state.dispatcher.max_running_per_workspace = 1
    assert wait_for(user_a, run["id"], {"waiting_for_approval"})["status"] == "waiting_for_approval"


# --- state-transition matrix ---------------------------------------------------------------------

ACTIONS = {
    "approve": lambda c, r: c.post(f"{API}/runs/{r}/approve", json={"step_key": "review"}),
    "reject": lambda c, r: c.post(f"{API}/runs/{r}/reject", json={"step_key": "review", "comment": "No"}),
    "cancel": lambda c, r: c.post(f"{API}/runs/{r}/cancel"),
    "retry": lambda c, r: c.post(f"{API}/runs/{r}/retry"),
}
# (status before, action) -> (HTTP status, status after)
TRANSITIONS = {
    ("queued", "approve"): (409, "queued"), ("queued", "reject"): (409, "queued"),
    ("queued", "cancel"): (200, "cancelled"), ("queued", "retry"): (409, "queued"),
    ("running", "approve"): (409, "running"), ("running", "reject"): (409, "running"),
    ("running", "cancel"): (200, "running"), ("running", "retry"): (409, "running"),
    ("waiting_for_approval", "approve"): (200, "completed"), ("waiting_for_approval", "reject"): (200, "rejected"),
    ("waiting_for_approval", "cancel"): (200, "cancelled"), ("waiting_for_approval", "retry"): (409, "waiting_for_approval"),
    **{(s, a): (409, s) for s in ("completed", "cancelled", "rejected") for a in ACTIONS},
    ("failed", "approve"): (409, "failed"), ("failed", "reject"): (409, "failed"),
    ("failed", "cancel"): (409, "failed"), ("failed", "retry"): (200, "queued"),
}


@pytest.fixture
def frozen_run(app, user_a, sync_engine):
    """A run whose state each case sets directly; the scheduler is paused so nothing moves underneath."""
    run = wait_for(user_a, start(user_a, project_for(user_a, "Matrix")["id"])["id"], {"waiting_for_approval"})
    app.state.dispatcher.max_running_per_workspace = 0

    def put(status: str) -> str:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM approvals WHERE run_id = :r"), {"r": run["id"]})
            conn.execute(text("UPDATE step_runs SET status = CASE WHEN step_key = 'review' THEN 'awaiting_approval'"
                              " ELSE 'succeeded' END WHERE run_id = :r"), {"r": run["id"]})
            conn.execute(text("UPDATE workflow_runs SET status = :s, cancel_requested = false, retry_count = 0,"
                              " finished_at = NULL WHERE id = :r"), {"s": status, "r": run["id"]})
        return run["id"]

    return put


@pytest.mark.parametrize(("before", "action"), sorted(TRANSITIONS))
def test_run_state_transition_matrix(user_a, frozen_run, before, action) -> None:
    run_id = frozen_run(before)
    expected_code, expected_status = TRANSITIONS[(before, action)]
    res = ACTIONS[action](user_a, run_id)
    assert res.status_code == expected_code, res.text
    after = user_a.get(f"{API}/runs/{run_id}").json()
    assert after["status"] == expected_status
    if (before, action) == ("running", "cancel"):
        assert after["cancel_requested"] is True
