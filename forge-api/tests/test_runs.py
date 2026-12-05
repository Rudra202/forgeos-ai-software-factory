"""Persistent workflow runs: lifecycle, approval, rejection, cancellation, failure, retry, isolation, recovery."""

import json
import threading
import time
import uuid

import pytest
from forge_control.providers import MockProvider
from sqlalchemy import text

from api_helpers import register

API = "/api/v1"
TERMINAL = {"completed", "failed", "cancelled", "rejected"}


def wait_for(client, run_id, statuses, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"{API}/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} stuck in {run['status']} (wanted {statuses})")


def project_for(client, name="Proj"):
    ws = client.post(f"{API}/workspaces", json={"name": f"WS {name}"}).json()
    return client.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": name}).json()


def start(client, project_id, workflow="feature_development", task="Add a password reset endpoint"):
    res = client.post(f"{API}/projects/{project_id}/runs", json={"workflow_key": workflow, "task": task})
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def project_a(user_a):
    return project_for(user_a, "Alpha")


def set_provider(app, provider):
    app.state.dispatcher.provider = provider


# --- happy path, propagation, approval --------------------------------------------------------

def test_run_executes_in_order_pauses_for_approval_then_completes(app, user_a, project_a) -> None:
    run = start(user_a, project_a["id"])
    assert run["status"] in ("queued", "running") and len(run["steps"]) == 5
    run = wait_for(user_a, run["id"], {"waiting_for_approval"})

    steps = {s["step_key"]: s for s in run["steps"]}
    assert [s["step_key"] for s in run["steps"]] == ["requirements", "architecture", "implementation", "testing", "review"]
    assert steps["requirements"]["status"] == "succeeded" and steps["requirements"]["output"]["goal"].startswith("[MOCK]")
    assert steps["implementation"]["output"]["proposed_changes"] and steps["implementation"]["simulated"] is True
    assert steps["testing"]["status"] == "skipped" and steps["testing"]["output"]["executed_code"] is False
    assert steps["review"]["status"] == "awaiting_approval"
    times = [steps[k]["started_at"] for k in ("requirements", "architecture", "implementation")]
    assert times == sorted(times)
    assert run["provider"] == "mock" and run["provider_simulated"] is True
    assert run["decision"]["source"] == "rules" and run["decision"]["risk"] == "high"  # "password" is high-risk

    approved = user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review", "comment": "LGTM"})
    assert approved.status_code == 200
    done = wait_for(user_a, run["id"], {"completed"})
    assert done["finished_at"] and {s["step_key"]: s["status"] for s in done["steps"]}["review"] == "approved"
    assert done["approvals"][0]["user_display_name"] == "Alice" and done["approvals"][0]["comment"] == "LGTM"


def test_outputs_propagate_into_later_prompts(app, user_a, project_a) -> None:
    provider = MockProvider()
    set_provider(app, provider)
    run = start(user_a, project_a["id"])
    wait_for(user_a, run["id"], {"waiting_for_approval"})
    reviewer_prompt = next(c.messages[-1].content for c in provider.calls if "code reviewer" in c.messages[0].content)
    assert "Output of step 'requirements'" in reviewer_prompt and "Output of step 'implementation'" in reviewer_prompt
    assert "proposed changes" in reviewer_prompt


def test_resume_after_approval_continues_from_next_step(app, user_a, project_a, sync_engine) -> None:
    run = start(user_a, project_a["id"], workflow="security_review", task="Audit token handling")
    run = wait_for(user_a, run["id"], {"waiting_for_approval"})
    assert run["current_step_index"] == 2
    user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"})
    done = wait_for(user_a, run["id"], {"completed"})
    with sync_engine.connect() as conn:
        attempts = dict(conn.execute(text("SELECT step_key, attempts FROM step_runs WHERE run_id = :r"),
                                     {"r": run["id"]}).all())
    assert attempts == {"audit": 1, "review": 1}  # nothing re-executed on resume
    assert done["status"] == "completed"


def test_step_input_snapshot_records_params_and_previous_steps(user_a, project_a) -> None:
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    inputs = {s["step_key"]: s["input"] for s in run["steps"]}
    for snapshot in inputs.values():
        # Only what the engine hands the agent: no prompts, task text or provider details.
        assert set(snapshot) == {"params", "previous_steps"} and isinstance(snapshot["params"], dict)
    assert inputs["requirements"]["previous_steps"] == []
    assert inputs["architecture"]["previous_steps"] == [{"step_key": "requirements", "status": "succeeded"}]
    assert [p["step_key"] for p in inputs["review"]["previous_steps"]] == [
        "requirements", "architecture", "implementation", "testing"]
    assert {p["step_key"]: p["status"] for p in inputs["review"]["previous_steps"]}["testing"] == "skipped"
    step = user_a.get(f"{API}/runs/{run['id']}/steps/implementation").json()
    assert step["input"] == inputs["implementation"]


# --- rejection & approval validation ----------------------------------------------------------

def test_rejection_requires_comment_and_ends_run(user_a, project_a) -> None:
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    assert user_a.post(f"{API}/runs/{run['id']}/reject", json={"step_key": "review"}).status_code == 422
    assert user_a.post(f"{API}/runs/{run['id']}/reject", json={"step_key": "review", "comment": " "}).status_code == 422
    res = user_a.post(f"{API}/runs/{run['id']}/reject", json={"step_key": "review", "comment": "Too risky"})
    assert res.status_code == 200 and res.json()["status"] == "rejected"
    assert "Too risky" in res.json()["error"]
    # A decided checkpoint can't be decided again.
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 409


def test_approval_must_target_the_awaiting_step(user_a, project_a) -> None:
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "requirements"}).status_code == 409
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "Bad Key"}).status_code == 422


def test_viewer_can_read_but_not_approve_cancel_or_start(user_a, user_b, project_a) -> None:
    user_a.post(f"{API}/workspaces/{project_a['workspace_id']}/members", json={"email": "bob@example.com", "role": "viewer"})
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    assert user_b.get(f"{API}/runs/{run['id']}").status_code == 200
    assert user_b.get(f"{API}/runs/{run['id']}/events").status_code == 200
    assert user_b.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 403
    assert user_b.post(f"{API}/runs/{run['id']}/reject", json={"step_key": "review", "comment": "x"}).status_code == 403
    assert user_b.post(f"{API}/runs/{run['id']}/cancel").status_code == 403
    assert user_b.post(f"{API}/projects/{project_a['id']}/runs",
                       json={"workflow_key": "feature_development", "task": "do it"}).status_code == 403
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "waiting_for_approval"


def test_editor_member_can_approve(user_a, user_b, project_a) -> None:
    user_a.post(f"{API}/workspaces/{project_a['workspace_id']}/members", json={"email": "bob@example.com", "role": "editor"})
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    assert user_b.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 200
    done = wait_for(user_a, run["id"], {"completed"})
    assert done["approvals"][0]["user_display_name"] == "Bob"


# --- cancellation -----------------------------------------------------------------------------

def test_cancel_waiting_run_and_terminal_conflict(user_a, project_a) -> None:
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    res = user_a.post(f"{API}/runs/{run['id']}/cancel")
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    assert {s["step_key"]: s["status"] for s in res.json()["steps"]}["review"] == "cancelled"
    assert user_a.post(f"{API}/runs/{run['id']}/cancel").status_code == 409
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 409


def test_cancel_running_run_stops_before_next_step(app, user_a, project_a) -> None:
    gate, entered = threading.Event(), threading.Event()

    def slow(request):
        entered.set()
        gate.wait(5)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow))
    run = start(user_a, project_a["id"])
    # Cancel only once the first agent call is in flight; 'running' alone also covers classification.
    assert entered.wait(10)
    res = user_a.post(f"{API}/runs/{run['id']}/cancel")
    assert res.status_code == 200 and res.json()["cancel_requested"] is True
    gate.set()
    done = wait_for(user_a, run["id"], TERMINAL)
    assert done["status"] == "cancelled"
    statuses = [s["status"] for s in done["steps"]]
    assert statuses[0] == "succeeded" and set(statuses[1:]) == {"cancelled"}


def test_cancel_during_approval_step_does_not_pause(app, user_a, project_a) -> None:
    """A cancel requested while the approval step's agent runs must end the run, not leave it waiting."""
    gate, entered = threading.Event(), threading.Event()

    def slow_reviewer(request):
        if "code reviewer" in request.messages[0].content:
            entered.set()
            gate.wait(5)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow_reviewer))
    run = start(user_a, project_a["id"])
    assert entered.wait(10)
    assert user_a.post(f"{API}/runs/{run['id']}/cancel").json()["cancel_requested"] is True
    gate.set()
    done = wait_for(user_a, run["id"], TERMINAL | {"waiting_for_approval"})
    assert done["status"] == "cancelled"
    steps = {s["step_key"]: s["status"] for s in done["steps"]}
    assert steps["requirements"] == "succeeded" and steps["review"] == "cancelled"
    assert user_a.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 409


# --- failure and retry ------------------------------------------------------------------------

def test_agent_failure_fails_run_and_keeps_earlier_results(app, user_a, project_a) -> None:
    def invalid_for_architect(request):
        if "software architect" in request.messages[0].content:
            return "this is not JSON"
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(invalid_for_architect))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    steps = {s["step_key"]: s for s in run["steps"]}
    assert run["status"] == "failed" and "Output validation failed" in run["error"]
    assert steps["requirements"]["status"] == "succeeded" and steps["requirements"]["output"]["goal"]
    assert steps["architecture"]["status"] == "failed" and steps["implementation"]["status"] == "pending"


def test_step_retry_is_recorded(app, user_a, project_a) -> None:
    calls = {"developer": 0}

    def flaky_developer(request):
        if "senior developer" in request.messages[0].content:
            calls["developer"] += 1
            if calls["developer"] == 1:
                return "{broken"
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(flaky_developer))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    impl = next(s for s in run["steps"] if s["step_key"] == "implementation")
    assert impl["status"] == "succeeded" and impl["attempts"] == 2
    messages = [e["message"] for e in user_a.get(f"{API}/runs/{run['id']}/events").json()]
    assert any("retrying" in m for m in messages)


def test_failed_run_can_be_retried_from_failed_step(app, user_a, project_a, sync_engine) -> None:
    broken = {"on": True}

    def architect_until_fixed(request):
        if broken["on"] and "software architect" in request.messages[0].content:
            return "this is not JSON"
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(architect_until_fixed))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    assert run["status"] == "failed" and run["current_step_index"] == 1

    broken["on"] = False
    assert run["retry_count"] == 0 and run["last_retried_at"] is None
    res = user_a.post(f"{API}/runs/{run['id']}/retry")
    assert res.status_code == 200 and res.json()["status"] in ("queued", "running") and res.json()["error"] is None
    assert res.json()["retry_count"] == 1 and res.json()["last_retried_at"]
    done = wait_for(user_a, run["id"], {"waiting_for_approval"})
    steps = {s["step_key"]: s for s in done["steps"]}
    assert steps["architecture"]["status"] == "succeeded" and steps["implementation"]["status"] == "succeeded"
    with sync_engine.connect() as conn:
        attempts = dict(conn.execute(text("SELECT step_key, attempts FROM step_runs WHERE run_id = :r"),
                                     {"r": run["id"]}).all())
        actions = [r[0] for r in conn.execute(text("SELECT action FROM audit_logs WHERE target_id = :r"),
                                              {"r": run["id"]}).all()]
    assert attempts["requirements"] == 1  # earlier successful step was not re-executed
    assert "run.retry" in actions
    # Only failed runs qualify.
    assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 409


def test_retry_requires_editor_and_membership(app, user_a, user_b, project_a) -> None:
    set_provider(app, MockProvider(lambda r: "not JSON" if "software architect" in r.messages[0].content
                                   else MockProvider._default_text(r)))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    assert run["status"] == "failed"
    assert user_b.post(f"{API}/runs/{run['id']}/retry").status_code == 404  # outsider: invisible
    user_a.post(f"{API}/workspaces/{project_a['workspace_id']}/members", json={"email": "bob@example.com", "role": "viewer"})
    assert user_b.post(f"{API}/runs/{run['id']}/retry").status_code == 403  # viewer: read-only
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "failed"


# --- validation -------------------------------------------------------------------------------

def test_start_validation(user_a, project_a) -> None:
    url = f"{API}/projects/{project_a['id']}/runs"
    assert user_a.post(url, json={"workflow_key": "nope_workflow", "task": "do something"}).status_code == 404
    assert user_a.post(url, json={"workflow_key": "feature_development", "task": "x"}).status_code == 422
    assert user_a.post(url, json={"workflow_key": "feature_development", "task": "ok task", "status": "completed"}
                       ).status_code == 422
    user_a.patch(f"{API}/projects/{project_a['id']}", json={"status": "archived"})
    assert user_a.post(url, json={"workflow_key": "feature_development", "task": "do something"}).status_code == 409


def test_step_and_event_endpoints(user_a, project_a) -> None:
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    step = user_a.get(f"{API}/runs/{run['id']}/steps/implementation").json()
    assert step["agent_key"] == "developer" and step["output"]["summary"]
    assert user_a.get(f"{API}/runs/{run['id']}/steps/ghost").status_code == 404
    events = user_a.get(f"{API}/runs/{run['id']}/events").json()
    assert events and [e["id"] for e in events] == sorted(e["id"] for e in events)
    later = user_a.get(f"{API}/runs/{run['id']}/events", params={"after": events[2]["id"]}).json()
    assert later and all(e["id"] > events[2]["id"] for e in later)
    runs = user_a.get(f"{API}/projects/{project_a['id']}/runs").json()
    assert [r["id"] for r in runs] == [run["id"]]


def test_audit_records_run_actions(user_a, project_a, sync_engine) -> None:
    r1 = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    user_a.post(f"{API}/runs/{r1['id']}/approve", json={"step_key": "review"})
    r2 = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    user_a.post(f"{API}/runs/{r2['id']}/reject", json={"step_key": "review", "comment": "no"})
    r3 = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    user_a.post(f"{API}/runs/{r3['id']}/cancel")
    with sync_engine.connect() as conn:
        actions = list(conn.execute(text("SELECT action FROM audit_logs WHERE action LIKE 'run.%' ORDER BY id")).scalars())
    assert actions == ["run.start", "run.approve", "run.start", "run.reject", "run.start", "run.cancel"]


# --- isolation --------------------------------------------------------------------------------

def test_two_user_run_isolation(user_a, user_b, project_a) -> None:
    project_b = project_for(user_b, "Bravo")
    run_a = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    run_b = wait_for(user_b, start(user_b, project_b["id"])["id"], {"waiting_for_approval"})

    for client, run, project in ((user_b, run_a, project_a), (user_a, run_b, project_b)):
        rid = run["id"]
        assert client.get(f"{API}/runs/{rid}").status_code == 404
        assert client.get(f"{API}/runs/{rid}/events").status_code == 404
        assert client.get(f"{API}/runs/{rid}/steps/review").status_code == 404
        assert client.get(f"{API}/projects/{project['id']}/runs").status_code == 404
        assert client.post(f"{API}/runs/{rid}/approve", json={"step_key": "review"}).status_code == 404
        assert client.post(f"{API}/runs/{rid}/reject", json={"step_key": "review", "comment": "x"}).status_code == 404
        assert client.post(f"{API}/runs/{rid}/cancel").status_code == 404
        assert client.post(f"{API}/projects/{project['id']}/runs",
                           json={"workflow_key": "feature_development", "task": "inject"}).status_code == 404
    assert user_a.get(f"{API}/runs/{run_a['id']}").json()["status"] == "waiting_for_approval"
    assert user_b.get(f"{API}/runs/{run_b['id']}").json()["status"] == "waiting_for_approval"
    assert user_a.get(f"{API}/runs/{uuid.uuid4()}").status_code == 404


# --- persistence & restart --------------------------------------------------------------------

def test_restart_recovery_marks_interrupted_and_requeues(app, user_a, project_a, sync_engine) -> None:
    stale = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    queued = wait_for(user_a, start(user_a, project_a["id"], workflow="security_review",
                                    task="Audit secrets handling")["id"], {"waiting_for_approval"})
    with sync_engine.begin() as conn:
        # Simulate a crash mid-step for one run, and a resumed-but-unclaimed run for the other.
        conn.execute(text("UPDATE workflow_runs SET status='running' WHERE id = :r"), {"r": stale["id"]})
        conn.execute(text("UPDATE step_runs SET status='running' WHERE run_id = :r AND step_key='review'"),
                     {"r": stale["id"]})
        conn.execute(text("UPDATE step_runs SET status='approved' WHERE run_id = :r AND step_key='review'"),
                     {"r": queued["id"]})
        conn.execute(text("UPDATE workflow_runs SET status='queued' WHERE id = :r"), {"r": queued["id"]})

    report = app.state.dispatcher.recover()
    assert report == {"interrupted": [stale["id"]], "requeued": [queued["id"]]}

    failed = user_a.get(f"{API}/runs/{stale['id']}").json()
    assert failed["status"] == "failed" and "Interrupted" in failed["error"]
    review = next(s for s in failed["steps"] if s["step_key"] == "review")
    assert review["status"] == "interrupted"
    assert {s["step_key"]: s["status"] for s in failed["steps"]}["requirements"] == "succeeded"  # results kept
    assert wait_for(user_a, queued["id"], TERMINAL)["status"] == "completed"


def test_retry_after_crash_resumes_at_interrupted_step_and_keeps_earlier_outputs(
        app, user_a, project_a, sync_engine) -> None:
    gate, entered = threading.Event(), threading.Event()

    def slow_developer(request):
        if "senior developer" in request.messages[0].content:
            entered.set()
            gate.wait(5)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow_developer))
    run = start(user_a, project_a["id"])
    assert entered.wait(10)
    # The in-flight step is tracked, not just the last checkpoint.
    assert user_a.get(f"{API}/runs/{run['id']}").json()["current_step_index"] == 2
    gate.set()
    run = wait_for(user_a, run["id"], {"waiting_for_approval"})
    before = {s["step_key"]: s for s in run["steps"]}

    with sync_engine.begin() as conn:
        # Recreate the state a crash during step 3 ('implementation') leaves behind.
        conn.execute(text("UPDATE workflow_runs SET status='running', current_step_index=2 WHERE id = :r"),
                     {"r": run["id"]})
        conn.execute(text("UPDATE step_runs SET status='running' WHERE run_id = :r AND step_key='implementation'"),
                     {"r": run["id"]})
        conn.execute(text("UPDATE step_runs SET status='pending' WHERE run_id = :r AND position > 2"),
                     {"r": run["id"]})
    app.state.dispatcher.recover()
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "failed"

    assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 200
    done = wait_for(user_a, run["id"], {"waiting_for_approval"})
    after = {s["step_key"]: s for s in done["steps"]}
    for key in ("requirements", "architecture"):
        assert after[key]["status"] == "succeeded" and after[key]["attempts"] == 1
        assert after[key]["output"] == before[key]["output"]
        assert after[key]["finished_at"] == before[key]["finished_at"]  # not re-executed
    assert after["implementation"]["status"] == "succeeded"


def test_retry_refused_on_archived_project(app, user_a, project_a, sync_engine) -> None:
    set_provider(app, MockProvider(lambda r: "not JSON" if "software architect" in r.messages[0].content
                                   else MockProvider._default_text(r)))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE projects SET status='archived' WHERE id = :p"), {"p": project_a["id"]})
    res = user_a.post(f"{API}/runs/{run['id']}/retry")
    assert res.status_code == 409 and "Archived" in res.json()["detail"]


def test_retry_refused_when_workflow_definition_changed(app, user_a, project_a, sync_engine) -> None:
    set_provider(app, MockProvider(lambda r: "not JSON" if "software architect" in r.messages[0].content
                                   else MockProvider._default_text(r)))
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    assert run["status"] == "failed"
    with sync_engine.begin() as conn:
        # Persisted steps no longer match the registered definition (as after a workflow edit).
        conn.execute(text("UPDATE step_runs SET step_key='renamed' WHERE run_id = :r AND step_key='testing'"),
                     {"r": run["id"]})
    res = user_a.post(f"{API}/runs/{run['id']}/retry")
    assert res.status_code == 409 and "definition changed" in res.json()["detail"]
    assert user_a.get(f"{API}/runs/{run['id']}").json()["status"] == "failed"  # untouched


def test_hook_failure_fails_run_marks_step_interrupted_and_logs_event(app, user_a, project_a, monkeypatch) -> None:
    """A persistence error inside a hook escapes the engine; the run must end failed, visibly, without leaking detail."""
    from app.services import run_dispatcher

    original = run_dispatcher.DbRunHooks.step_finished

    def broken_step_finished(self, step, result, attempts):
        if step.key == "architecture":
            raise RuntimeError("connection lost: internal-secret-detail")
        return original(self, step, result, attempts)

    monkeypatch.setattr(run_dispatcher.DbRunHooks, "step_finished", broken_step_finished)
    run = wait_for(user_a, start(user_a, project_a["id"])["id"], TERMINAL)
    assert run["status"] == "failed" and run["error"] == "Internal error: RuntimeError"
    steps = {s["step_key"]: s for s in run["steps"]}
    assert steps["requirements"]["status"] == "succeeded"
    assert steps["architecture"]["status"] == "interrupted" and steps["implementation"]["status"] == "pending"
    events = user_a.get(f"{API}/runs/{run['id']}/events").json()
    assert any(e["level"] == "error" and e["message"] == "Run failed: Internal error: RuntimeError" for e in events)
    assert "internal-secret-detail" not in json.dumps(run) + json.dumps(events)

    monkeypatch.undo()  # persistence healthy again: retry resumes at the interrupted step
    assert run["current_step_index"] == 1
    assert user_a.post(f"{API}/runs/{run['id']}/retry").status_code == 200
    done = wait_for(user_a, run["id"], {"waiting_for_approval"})
    assert {s["step_key"]: s["attempts"] for s in done["steps"]}["requirements"] == 1


def test_approve_refused_on_archived_project_but_reject_and_cancel_allowed(user_a, project_a) -> None:
    r1 = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    r2 = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    assert user_a.patch(f"{API}/projects/{project_a['id']}", json={"status": "archived"}).status_code == 200
    res = user_a.post(f"{API}/runs/{r1['id']}/approve", json={"step_key": "review"})
    assert res.status_code == 409 and "Archived" in res.json()["detail"]
    assert user_a.get(f"{API}/runs/{r1['id']}").json()["status"] == "waiting_for_approval"
    res = user_a.post(f"{API}/runs/{r1['id']}/reject", json={"step_key": "review", "comment": "Project archived"})
    assert res.status_code == 200 and res.json()["status"] == "rejected"
    res = user_a.post(f"{API}/runs/{r2['id']}/cancel")
    assert res.status_code == 200 and res.json()["status"] == "cancelled"


def test_project_delete_refused_while_a_run_is_executing(app, user_a, project_a) -> None:
    gate, entered = threading.Event(), threading.Event()

    def slow(request):
        entered.set()
        gate.wait(5)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow))
    run = start(user_a, project_a["id"])
    assert entered.wait(10)  # a worker is inside a step
    url = f"{API}/projects/{project_a['id']}"
    res = user_a.delete(url, params={"confirm": project_a["name"]})
    assert res.status_code == 409 and "running workflow run" in res.json()["detail"]
    assert user_a.get(f"{API}/runs/{run['id']}").status_code == 200  # nothing deleted
    assert user_a.post(f"{API}/runs/{run['id']}/cancel").status_code == 200
    gate.set()
    assert wait_for(user_a, run["id"], TERMINAL)["status"] == "cancelled"
    assert user_a.delete(url, params={"confirm": project_a["name"]}).status_code == 204
    assert user_a.get(f"{API}/runs/{run['id']}").status_code == 404  # runs went with the project


def test_run_history_keyset_paging_and_bounds(user_a, user_b, project_a) -> None:
    ids = [wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})["id"] for _ in range(3)]
    url = f"{API}/projects/{project_a['id']}/runs"
    everything = [r["id"] for r in user_a.get(url).json()]
    assert set(everything) == set(ids) and len(everything) == 3

    page1 = [r["id"] for r in user_a.get(url, params={"limit": 2}).json()]
    page2 = [r["id"] for r in user_a.get(url, params={"limit": 2, "before": page1[-1]}).json()]
    assert page1 + page2 == everything  # newest first, no gaps or repeats
    assert user_a.get(url, params={"limit": 2, "before": page2[-1]}).json() == []

    for bad in ({"limit": 0}, {"limit": 101}, {"before": "not-a-uuid"}):
        assert user_a.get(url, params=bad).status_code == 422
    assert user_a.get(url, params={"before": str(uuid.uuid4())}).status_code == 404
    # A cursor from another tenant's project is treated as unknown, never used to page.
    project_b = project_for(user_b, "Bravo")
    run_b = wait_for(user_b, start(user_b, project_b["id"])["id"], {"waiting_for_approval"})
    assert user_a.get(url, params={"before": run_b["id"]}).status_code == 404


def test_active_run_limit_per_project(app, user_a, project_a) -> None:
    app.state.settings.max_active_runs_per_project = 2
    gate = threading.Event()

    def slow(request):
        gate.wait(10)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow))
    try:
        r1, r2 = start(user_a, project_a["id"]), start(user_a, project_a["id"])
        res = user_a.post(f"{API}/projects/{project_a['id']}/runs",
                          json={"workflow_key": "feature_development", "task": "One too many"})
        assert res.status_code == 429 and res.headers["Retry-After"] == "30" and "limit 2" in res.json()["detail"]
        assert len(user_a.get(f"{API}/projects/{project_a['id']}/runs").json()) == 2  # nothing persisted
    finally:
        gate.set()
    for run in (r1, r2):
        wait_for(user_a, run["id"], {"waiting_for_approval"})
    # Runs paused for approval cost nothing, so they don't count against the limit.
    assert wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})


def test_approve_that_requeues_counts_against_active_run_limit(app, user_a, project_a) -> None:
    from forge_control.workflows import StepDef, WorkflowDefinition

    # Built-in workflows approve on their last step (approval completes the run); this one resumes after it.
    app.state.dispatcher.registries.workflows.register("gated_flow", WorkflowDefinition(
        key="gated_flow", name="Gated", description="Approval in the middle",
        steps=(StepDef(key="requirements", agent_key="project_manager", title="Req", requires_approval=True),
               StepDef(key="architecture", agent_key="architect", title="Arch"))))
    app.state.settings.max_active_runs_per_project = 1
    r1 = wait_for(user_a, start(user_a, project_a["id"], workflow="gated_flow")["id"], {"waiting_for_approval"})
    r2 = wait_for(user_a, start(user_a, project_a["id"], workflow="gated_flow")["id"], {"waiting_for_approval"})

    gate, entered = threading.Event(), threading.Event()

    def slow(request):
        entered.set()
        gate.wait(10)
        return MockProvider._default_text(request)

    set_provider(app, MockProvider(slow))
    try:
        assert user_a.post(f"{API}/runs/{r1['id']}/approve", json={"step_key": "requirements"}).status_code == 200
        assert entered.wait(10)  # r1 re-queued and executing: the project is at its limit
        res = user_a.post(f"{API}/runs/{r2['id']}/approve", json={"step_key": "requirements"})
        assert res.status_code == 429 and "limit 1" in res.json()["detail"]
        assert user_a.get(f"{API}/runs/{r2['id']}").json()["status"] == "waiting_for_approval"  # nothing recorded
        assert user_a.get(f"{API}/runs/{r2['id']}").json()["approvals"] == []
    finally:
        gate.set()
    assert wait_for(user_a, r1["id"], TERMINAL)["status"] == "completed"
    assert user_a.post(f"{API}/runs/{r2['id']}/approve", json={"step_key": "requirements"}).status_code == 200
    assert wait_for(user_a, r2["id"], TERMINAL)["status"] == "completed"


def test_concurrent_retry_and_project_delete_never_deadlock(app, user_a, make_client) -> None:
    """Retry and delete both lock project -> run; opposite orders used to be able to deadlock (500)."""
    from api_helpers import PASSWORD

    second = make_client()
    assert second.post(f"{API}/auth/login", json={"email": "alice@example.com", "password": PASSWORD}).status_code == 200
    set_provider(app, MockProvider(lambda r: "not JSON" if "software architect" in r.messages[0].content
                                   else MockProvider._default_text(r)))
    for i in range(4):
        project = project_for(user_a, f"Race {i}")
        run = wait_for(user_a, start(user_a, project["id"])["id"], TERMINAL)
        assert run["status"] == "failed"
        barrier, results, errors = threading.Barrier(2), {}, []

        def call(name, fn):
            try:
                barrier.wait(5)
                results[name] = fn().status_code
            except Exception as exc:  # noqa: BLE001 - surfaced below; TestClient re-raises server errors
                errors.append(f"{name}: {type(exc).__name__}: {exc}")

        threads = [
            threading.Thread(target=call, args=("retry", lambda: user_a.post(f"{API}/runs/{run['id']}/retry"))),
            threading.Thread(target=call, args=("delete", lambda: second.delete(
                f"{API}/projects/{project['id']}", params={"confirm": project["name"]}))),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not errors, errors
        assert results["retry"] in (200, 404) and results["delete"] in (204, 409), results
        if results["delete"] == 204:
            assert user_a.get(f"{API}/runs/{run['id']}").status_code == 404
        else:  # retry won and its run was executing; the project and run survive
            assert user_a.get(f"{API}/runs/{run['id']}").status_code == 200


def test_run_state_survives_new_app_instance(user_a, project_a, settings) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    run = wait_for(user_a, start(user_a, project_a["id"])["id"], {"waiting_for_approval"})
    cookie = user_a.cookies.get("forge_session")
    with TestClient(create_app(settings), headers={"X-Forge-Request": "1"}) as fresh:
        fresh.cookies.set("forge_session", cookie)
        again = fresh.get(f"{API}/runs/{run['id']}").json()
        assert again["status"] == "waiting_for_approval"
        assert json.dumps(again["steps"]) == json.dumps(run["steps"])
        assert fresh.post(f"{API}/runs/{run['id']}/approve", json={"step_key": "review"}).status_code == 200
        assert wait_for(fresh, run["id"], TERMINAL)["status"] == "completed"
