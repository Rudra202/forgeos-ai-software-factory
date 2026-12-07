"""App Builder 2.0 API: agent events, stage/progress, cancellation, recovery, from_version and the preview lifecycle.

The agent itself is forge-control's (tested there). Here ``run_app_agent`` is replaced by a scripted stand-in that
follows the §3.1 contract, so these tests pin the API behaviour: persistence, ordering, authorization, limits and
failure handling. Previews use the real default provider (blocked) and, for the lifecycle only, an in-memory fake
that never runs anything. No network, no model calls, nothing executed.
"""

from __future__ import annotations

import threading
import time
import types

import pytest
from forge_control.appbuilder import STAGES, AgentCancelled, AgentEvent, AppFile, GenerationError, GenerationResult
from forge_control.appbuilder.preview import REQUIRED_PREVIEW_ISOLATION, PreviewCapabilities, PreviewProvider
from forge_control.providers import ProviderError
from sqlalchemy import text

from app.models.appbuilder import MAX_EVENTS_PER_VERSION
from app.services import appbuilder_worker as worker_module
from app.services.appbuilder_worker import CANCELLED, EVENTS_DROPPED, INTERRUPTED

API = "/api/v1"
FILES = {"package.json": '{"name": "x", "scripts": {"dev": "next dev", "build": "next build"}}',
         "app/page.tsx": "export default function Page() { return <h1>Hi</h1>; }",
         "app/layout.tsx": "export default function L({children}) { return children; }"}
REQS = [{"id": "R1", "kind": "functional", "text": "Show a greeting"}]
PLAN = {"summary": "One page", "files": [{"path": "app/page.tsx", "purpose": "home"}], "decisions": ["App Router"]}
INSPECTION = [{"id": "I1", "severity": "warning", "path": "app/page.tsx", "message": "Empty-ish page",
               "source": "inspection"}]
REVIEW = [{"id": "V1", "severity": "info", "path": None, "message": "Looks fine", "source": "review"}]


class FakeAgent:
    """A §3.1-shaped stand-in for ``run_app_agent``. ``gate``/``pause_at`` hold the build inside a stage."""

    def __init__(self, *, files=FILES, fail=None, pause_at=None, extra_events=0, simulated=False):
        self.files, self.fail, self.pause_at, self.extra_events = files, fail, pause_at, extra_events
        self.simulated = simulated
        self.calls: list[dict] = []
        self.paused = threading.Event()
        self.gate = threading.Event()

    def __call__(self, provider, request, *, name, simulated, base=None, base_version=None, options=None,
                 on_event=lambda e: None, should_cancel=lambda: False, latest_version=None, **_):
        self.calls.append({"request": request, "base": base, "base_version": base_version, "options": options,
                           "latest": latest_version() if latest_version else None})

        def emit(stage, kind, message, **data):
            on_event(AgentEvent(stage=stage, kind=kind, message=message, data=data, simulated=self.simulated))

        for stage in STAGES:
            if should_cancel():
                emit(stage, "message", "Cancelled", status="cancelled")
                raise AgentCancelled("cancelled")
            emit(stage, "stage_started", f"{stage} started")
            if stage == self.pause_at:
                self.paused.set()
                assert self.gate.wait(10)
            if stage == "generate":
                for i in range(self.extra_events):
                    emit(stage, "file_written", f"wrote {i}", path=f"f{i}")
                if isinstance(self.fail, Exception):
                    emit(stage, "stage_failed", "Generation failed")
                    raise self.fail
            if stage == "inspect":
                emit(stage, "finding", "Empty-ish page", severity="warning", path="app/page.tsx")
            emit(stage, "stage_completed", f"{stage} done")
        files = [AppFile(p, c) for p, c in self.files.items()]
        gen = GenerationResult(files=files, summary="Built it", changed=sorted(self.files), deleted=[],
                               provider="anthropic", model="claude-test", simulated=False, usage={"output_tokens": 5})
        return types.SimpleNamespace(generation=gen, requirements=REQS, plan=PLAN, inspection=INSPECTION,
                                     review=REVIEW, improved=True, model_calls=3)


@pytest.fixture
def agent(app, monkeypatch):
    def install(fake: FakeAgent) -> FakeAgent:
        monkeypatch.setattr(worker_module, "run_app_agent", fake)
        app.state.appbuilder_worker.simulated = False
        return fake
    return install


def workspace(client, name="WS"):
    res = client.post(f"{API}/workspaces", json={"name": name, "description": ""})
    assert res.status_code == 201, res.text
    return res.json()


def create(client, ws_id, name="Todo", prompt="A todo list app with filters"):
    return client.post(f"{API}/app-builder/apps", json={"workspace_id": ws_id, "name": name, "prompt": prompt})


def wait(client, pid, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app = client.get(f"{API}/projects/{pid}/app").json()
        if app["active_version"] is None:
            return app
        time.sleep(0.05)
    raise AssertionError("build did not finish")


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def events(client, pid, v, **params):
    res = client.get(f"{API}/projects/{pid}/app/versions/{v}/events", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def add_member(owner, ws_id, email="bob@example.com", role="viewer"):
    assert owner.post(f"{API}/workspaces/{ws_id}/members", json={"email": email, "role": role}).status_code == 201


def sql(sync_engine, statement, **params):
    with sync_engine.begin() as conn:
        return conn.execute(text(statement), params)


# --- agent lifecycle ----------------------------------------------------------------------------------------------


def test_status_reports_agent_and_blocked_preview(user_a):
    s = user_a.get(f"{API}/app-builder/status").json()
    assert s["agent"]["stages"] == list(STAGES)
    assert s["agent"]["ai_review"] is True and s["agent"]["max_improve_rounds"] == 1
    assert s["agent"]["max_model_calls"] == 4
    assert s["preview"]["provider"] == "disabled" and s["preview"]["available"] is False
    assert s["preview"]["missing"] and s["preview_available"] is False


def test_agent_events_stage_progress_and_results_are_persisted(agent, user_a):
    fake = agent(FakeAgent())
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    app = wait(user_a, pid)
    v = app["versions"][0]
    assert v["status"] == "succeeded" and v["stage"] == "ready" and v["progress"] == 100 and v["model_calls"] == 3
    assert v["source_version"] is None
    detail = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert detail["requirements"] == REQS and detail["plan"] == PLAN and detail["improved"] is True
    assert detail["inspection"] == INSPECTION and detail["review"] == REVIEW
    assert fake.calls[0]["options"].ai_review is True and fake.calls[0]["options"].max_improve_rounds == 1

    page = events(user_a, pid, 1)
    evs = page["events"]
    assert page["done"] is True and [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
    assert page["next_after"] == evs[-1]["seq"]
    started = [e["stage"] for e in evs if e["kind"] == "stage_started"]
    assert started == list(STAGES)  # every stage, in order
    finding = next(e for e in evs if e["kind"] == "finding")
    assert finding["level"] == "warning" and finding["data"]["path"] == "app/page.tsx"
    assert set(evs[0]) == {"seq", "stage", "kind", "level", "message", "data", "simulated", "created_at"}

    # Keyset paging: no duplicates, no gaps; an empty page echoes ``after``.
    seen, after = [], 0
    while True:
        p = events(user_a, pid, 1, after=after, limit=4)
        if not p["events"]:
            assert p["next_after"] == after
            break
        seen += [e["seq"] for e in p["events"]]
        after = p["next_after"]
    assert seen == [e["seq"] for e in evs]


def test_progress_is_visible_while_running_then_cancel_stops_at_next_stage(agent, user_a):
    fake = agent(FakeAgent(pause_at="generate"))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    assert fake.paused.wait(10)
    v = user_a.get(f"{API}/projects/{pid}/app").json()["versions"][0]
    assert v["status"] == "running" and v["stage"] == "generate" and 0 < v["progress"] < 100
    assert events(user_a, pid, 1)["done"] is False

    res = user_a.post(f"{API}/projects/{pid}/app/versions/1/cancel")
    assert res.status_code == 200 and res.json()["status"] == "running"  # stops at the next stage boundary
    fake.gate.set()
    app = wait(user_a, pid)
    v = app["versions"][0]
    assert v["status"] == "cancelled" and v["error"] == CANCELLED and app["current_version"] is None
    assert user_a.get(f"{API}/projects/{pid}/app/versions/1").json()["files"] == []
    page = events(user_a, pid, 1)
    assert page["done"] is True and page["events"][-1]["data"].get("status") == "cancelled"
    # Cancelled builds free the project for a new request; cancelling again is a conflict.
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/cancel").status_code == 409
    agent(FakeAgent())
    assert user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "Try again"}).status_code == 202
    assert wait(user_a, pid)["current_version"] == 2


def test_cancel_a_queued_build_is_immediate_and_audited(app, agent, user_a, sync_engine):
    fake = agent(FakeAgent())
    app.state.appbuilder_worker.stop()
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    res = user_a.post(f"{API}/projects/{pid}/app/versions/1/cancel")
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    app.state.appbuilder_worker.start()
    time.sleep(0.3)
    assert fake.calls == []  # never started
    assert user_a.get(f"{API}/projects/{pid}/app").json()["versions"][0]["status"] == "cancelled"
    assert sql(sync_engine, "SELECT count(*) FROM audit_logs WHERE action = 'appbuilder.cancel'").scalar() == 1


def test_result_arriving_after_a_cancel_request_is_discarded(agent, user_a, sync_engine):
    fake = agent(FakeAgent(pause_at="ready"))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    assert fake.paused.wait(10)
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/cancel").status_code == 200
    fake.gate.set()  # the fake does not re-check should_cancel after the last stage
    v = wait(user_a, pid)["versions"][0]
    assert v["status"] == "cancelled" and v["stage"] == "ready"
    assert sql(sync_engine, "SELECT files FROM app_versions").scalar() is None


@pytest.mark.parametrize(("failure", "expected"), [
    (ProviderError("Anthropic authentication failed (check FORGE_LLM_API_KEY)", kind="auth"), "(auth)"),
    (GenerationError("The model returned invalid JSON; nothing was saved."), "nothing was saved"),
    (RuntimeError("secret sk-ant-api03-XYZ at C:\\Users\\x"), "Internal error (RuntimeError)"),
])
def test_agent_failures_end_failed_with_a_safe_message(agent, user_a, failure, expected):
    agent(FakeAgent(fail=failure))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    app = wait(user_a, pid)
    v = app["versions"][0]
    assert v["status"] == "failed" and expected in v["error"] and app["current_version"] is None
    assert "sk-ant" not in v["error"] and "Users" not in v["error"]
    evs = events(user_a, pid, 1)["events"]
    assert evs[-1]["kind"] == "stage_failed" and evs[-1]["level"] == "error" and evs[-1]["stage"] == "generate"
    assert sum(e["kind"] == "stage_failed" for e in evs) == 1  # the worker does not duplicate the agent's event
    assert all("sk-ant" not in e["message"] for e in evs)


def test_restart_recovery_ends_running_builds(app, agent, user_a, sync_engine):
    agent(FakeAgent())
    worker = app.state.appbuilder_worker
    worker.stop()
    ws = workspace(user_a)["id"]
    p1 = create(user_a, ws, name="One").json()["project"]["id"]
    p2 = create(user_a, ws, name="Two").json()["project"]["id"]
    # Simulate a crash mid-build: both rows "running", one with a pending cancel request.
    sql(sync_engine, "UPDATE app_versions SET status = 'running', stage = 'generate'")
    sql(sync_engine, "UPDATE app_versions SET cancel_requested = true WHERE project_id = :p", p=p2)
    report = worker.recover()
    assert len(report["interrupted"]) == 2
    v1 = user_a.get(f"{API}/projects/{p1}/app").json()["versions"][0]
    v2 = user_a.get(f"{API}/projects/{p2}/app").json()["versions"][0]
    assert v1["status"] == "failed" and v1["error"] == INTERRUPTED
    assert v2["status"] == "cancelled" and v2["error"] == CANCELLED
    last = events(user_a, p1, 1)["events"][-1]
    assert last["kind"] == "stage_failed" and last["stage"] == "generate" and last["level"] == "error"
    worker.start()


def test_event_limit_per_version(agent, user_a, sync_engine):
    agent(FakeAgent(extra_events=MAX_EVENTS_PER_VERSION + 50))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    v = wait(user_a, pid, timeout=60)["versions"][0]
    assert v["status"] == "succeeded"
    assert sql(sync_engine, "SELECT count(*) FROM app_build_events").scalar() == MAX_EVENTS_PER_VERSION
    last = events(user_a, pid, 1, after=MAX_EVENTS_PER_VERSION - 1)["events"]
    assert len(last) == 1 and last[0]["message"] == EVENTS_DROPPED and last[0]["level"] == "warning"


def test_change_from_an_earlier_selected_version(agent, user_a):
    fake = agent(FakeAgent())
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    fake.files = {**FILES, "app/extra.tsx": "export const E = 1;"}
    assert user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "Add extra", "base_version": 1}).status_code == 202
    wait(user_a, pid)
    res = user_a.post(f"{API}/projects/{pid}/app/versions",
                      json={"prompt": "Improve the first one", "base_version": 2, "from_version": 1})
    assert res.status_code == 202, res.text
    assert res.json()["base_version"] == 2 and res.json()["source_version"] == 1
    wait(user_a, pid)
    call = fake.calls[-1]
    assert call["base_version"] == 1 and {f.path for f in call["base"]} == set(FILES)
    assert call["latest"] == 1  # head unchanged since the request: the agent sees no staleness
    # base_version is still the stale guard; an unknown or failed source is 404.
    assert user_a.post(f"{API}/projects/{pid}/app/versions",
                       json={"prompt": "x" * 5, "base_version": 1, "from_version": 1}).status_code == 409
    assert user_a.post(f"{API}/projects/{pid}/app/versions",
                       json={"prompt": "x" * 5, "base_version": 3, "from_version": 99}).status_code == 404


def test_new_endpoints_enforce_isolation_and_roles(app, agent, user_a, user_b):
    agent(FakeAgent())
    app.state.appbuilder_worker.stop()  # keep version 1 queued so cancel is meaningful
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    base = f"{API}/projects/{pid}/app"
    # Non-member: 404 everywhere, nothing revealed.
    assert user_b.get(f"{base}/versions/1/events").status_code == 404
    assert user_b.post(f"{base}/versions/1/cancel").status_code == 404
    assert user_b.post(f"{base}/versions/1/preview").status_code == 404
    assert user_b.get(f"{base}/preview").status_code == 404
    assert user_b.delete(f"{base}/preview").status_code == 404
    # Viewer: read yes, mutate no.
    add_member(user_a, ws["id"])
    assert user_b.get(f"{base}/versions/1/events").status_code == 200
    assert user_b.get(f"{base}/preview").status_code == 200
    assert user_b.post(f"{base}/versions/1/cancel").status_code == 403
    assert user_b.post(f"{base}/versions/1/preview").status_code == 403
    assert user_b.delete(f"{base}/preview").status_code == 403
    # Archived project: no cancel, no preview start.
    assert user_a.patch(f"{API}/projects/{pid}", json={"status": "archived"}).status_code == 200
    assert user_a.post(f"{base}/versions/1/cancel").status_code == 409
    assert user_a.post(f"{base}/versions/1/preview").status_code == 409
    # Unknown version / project.
    assert user_a.get(f"{base}/versions/7/events").status_code == 404
    assert user_a.get(f"{API}/projects/00000000-0000-0000-0000-000000000000/app/preview").status_code == 404
    app.state.appbuilder_worker.start()


@pytest.mark.parametrize("path", [
    "/versions/1/events?limit=0", "/versions/1/events?limit=501", "/versions/1/events?after=-1",
    "/versions/0/events", "/versions/99999999999/events", "/versions/abc/events", "/versions/1/events?after=x",
])
def test_malformed_requests_are_422(user_a, path):
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    assert user_a.get(f"{API}/projects/{pid}/app{path}").status_code == 422


def test_malformed_mutations_are_422(user_a):
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    assert user_a.post(f"{API}/projects/{pid}/app/versions/99999999999/preview").status_code == 422
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/cancel?x=1", content=b"{bad").status_code in (409, 422)
    assert user_a.post(f"{API}/projects/{pid}/app/versions",
                       json={"prompt": "change", "base_version": 1, "from_version": 0}).status_code == 422
    assert user_a.post(f"{API}/projects/not-a-uuid/app/versions/1/preview").status_code == 422


def test_new_mutations_require_csrf(make_client, user_a):
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    raw = make_client()
    raw.headers.pop("X-Forge-Request", None)
    raw.cookies = user_a.cookies
    assert raw.post(f"{API}/projects/{pid}/app/versions/1/cancel").status_code == 403
    assert raw.post(f"{API}/projects/{pid}/app/versions/1/preview").status_code == 403
    assert raw.delete(f"{API}/projects/{pid}/app/preview").status_code == 403
    evil = make_client()
    evil.cookies = user_a.cookies
    evil.headers["Origin"] = "https://evil.example"
    assert evil.post(f"{API}/projects/{pid}/app/versions/1/preview").status_code == 403


# --- preview ------------------------------------------------------------------------------------------------------


class SpyDisabled(PreviewProvider):
    """The real default provider's capabilities, with start/stop recorded (start must never be reached)."""

    key = "disabled"

    def __init__(self, inner):
        self.inner, self.started, self.stopped = inner, [], []

    def capabilities(self):
        return self.inner.capabilities()

    def start(self, files, *, preview_id, ttl_s):
        self.started.append(preview_id)
        raise AssertionError("a blocked provider must never be started")

    def stop(self, preview_id):
        self.stopped.append(preview_id)


class FakeValidated(PreviewProvider):
    """Lifecycle-only fake that claims full isolation. It runs nothing: start just returns ``url``."""

    key = "fake"

    def __init__(self, url="http://127.0.0.1:43123/"):
        self.url, self.started, self.stopped = url, [], []

    def capabilities(self):
        return PreviewCapabilities(provider="fake", available=True, validated=True,
                                   isolation={k: True for k in REQUIRED_PREVIEW_ISOLATION}, reason="ok")

    def start(self, files, *, preview_id, ttl_s):
        assert all(isinstance(f, AppFile) for f in files) and ttl_s == 900
        self.started.append(preview_id)
        return self.url

    def stop(self, preview_id):
        self.stopped.append(preview_id)


def use_preview(app, provider):
    app.state.preview_provider = provider
    app.state.appbuilder_worker.preview_provider = provider
    return provider


def test_preview_is_blocked_and_never_executes(app, user_a, sync_engine):
    spy = use_preview(app, SpyDisabled(app.state.preview_provider))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    base = f"{API}/projects/{pid}/app"
    assert user_a.get(f"{base}/preview").json() is None
    assert user_a.delete(f"{base}/preview").status_code == 404
    wait(user_a, pid)
    res = user_a.post(f"{base}/versions/1/preview")
    assert res.status_code == 201, res.text
    p = res.json()
    assert p["status"] == "blocked" and p["provider"] == "disabled" and p["url"] is None and p["version"] == 1
    assert p["reason"] and any("isolated runtime" in m for m in p["missing"])
    assert set(p) == {"id", "version", "status", "provider", "reason", "missing", "url", "created_at", "expires_at"}
    assert user_a.get(f"{base}/preview").json()["id"] == p["id"]
    stopped = user_a.delete(f"{base}/preview").json()
    assert stopped["status"] == "stopped" and stopped["url"] is None
    assert spy.started == [] and spy.stopped == []  # nothing was ever started, so nothing needed stopping
    assert sql(sync_engine, "SELECT count(*) FROM audit_logs WHERE action LIKE 'appbuilder.preview_%'").scalar() == 2
    # Only succeeded versions; unknown versions are 404.
    assert user_a.post(f"{base}/versions/5/preview").status_code == 404


def test_preview_requires_a_succeeded_version(app, agent, user_a):
    agent(FakeAgent(fail=GenerationError("bad output; nothing was saved.")))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/preview").status_code == 409


def test_preview_requests_count_toward_the_rate_limit(user_a, settings):
    settings.app_builder_max_requests_per_hour = 2
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/preview").status_code == 201
    res = user_a.post(f"{API}/projects/{pid}/app/versions/1/preview")
    assert res.status_code == 429 and "Retry-After" in res.headers


def test_preview_lifecycle_with_a_validated_provider(app, user_a, user_b, sync_engine):
    fake = use_preview(app, FakeValidated())
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    wait(user_a, pid)
    base = f"{API}/projects/{pid}/app"
    first = user_a.post(f"{base}/versions/1/preview").json()
    assert first["status"] == "running" and first["url"] == "http://127.0.0.1:43123/" and first["expires_at"]
    # A second start replaces (and stops) the first: one live preview per project.
    second = user_a.post(f"{base}/versions/1/preview").json()
    assert fake.stopped == [first["id"]] and second["id"] != first["id"]
    # Another workspace's user cannot see it, even knowing the preview ID (lookups are by project after access).
    assert user_b.get(f"{base}/preview").status_code == 404
    # Expiry: lazily on read, and by the worker's sweep.
    sql(sync_engine, "UPDATE app_previews SET expires_at = now() - interval '1 second' WHERE id = :i", i=second["id"])
    expired = user_a.get(f"{base}/preview").json()
    assert expired["status"] == "expired" and expired["url"] is None and second["id"] in fake.stopped
    third = user_a.post(f"{base}/versions/1/preview").json()
    sql(sync_engine, "UPDATE app_previews SET expires_at = now() - interval '1 second' WHERE id = :i", i=third["id"])
    assert app.state.appbuilder_worker.sweep_previews() == [third["id"]]
    assert user_a.get(f"{base}/preview").json()["status"] == "expired"
    # Restart stops every live preview.
    fourth = user_a.post(f"{base}/versions/1/preview").json()
    assert app.state.appbuilder_worker.recover()["previews_stopped"] == [fourth["id"]]
    assert user_a.get(f"{base}/preview").json()["status"] == "stopped"


@pytest.mark.parametrize("url", ["http://10.0.0.5:3000/", "https://127.0.0.1:3000/", "http://127.0.0.1/",
                                 "http://user:pw@127.0.0.1:3000/", "http://evil.example:3000/", "file:///C:/x",
                                 "http://127.0.0.1:22/", None])
def test_unsafe_preview_urls_are_never_exposed(app, user_a, url):
    fake = use_preview(app, FakeValidated(url=url))
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    wait(user_a, pid)
    p = user_a.post(f"{API}/projects/{pid}/app/versions/1/preview").json()
    assert p["status"] == "failed" and p["url"] is None and fake.stopped == [p["id"]]


def test_real_agent_in_demo_mode_reports_every_stage_honestly(app, user_a):
    """No stub: forge-control's agent in demo mode (no provider). Review/improve are skipped, never faked."""
    assert app.state.appbuilder_worker.simulated is True
    pid = create(user_a, workspace(user_a)["id"]).json()["project"]["id"]
    v = wait(user_a, pid)["versions"][0]
    assert v["status"] == "succeeded" and v["stage"] == "ready" and v["progress"] == 100 and v["model_calls"] == 0
    evs = events(user_a, pid, 1, limit=500)["events"]
    reached = []
    for e in evs:
        if e["kind"] in ("stage_started", "stage_skipped") and e["stage"] not in reached:
            reached.append(e["stage"])
    assert reached == list(STAGES)
    skipped = {e["stage"] for e in evs if e["kind"] == "stage_skipped"}
    assert {"review", "improve"} <= skipped
    assert all(e["simulated"] and e["message"].startswith("[DEMO]") for e in evs)
    detail = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert detail["requirements"] and detail["plan"]["source"] == "demo" and detail["review"] == []


@pytest.mark.parametrize(("kind", "data", "level"), [
    ("stage_failed", {}, "error"),
    ("message", {"level": "warning"}, "warning"),          # failed/malformed AI review or improve round
    ("stage_completed", {"level": "warning", "reviewed": False}, "warning"),
    ("finding", {"severity": "error"}, "error"),
    ("finding", {"severity": "info"}, "info"),
    ("message", {"level": "bogus"}, "info"),
])
def test_event_level_mapping(kind, data, level):
    assert worker_module.event_level(AgentEvent(stage="review", kind=kind, message="m", data=data,
                                                simulated=False)) == level


def test_stage_progress_is_monotonic_and_ends_at_100():
    values = [worker_module.stage_progress(s, k) for s in STAGES for k in ("stage_started", "stage_completed")]
    assert values == sorted(values) and values[-1] == 100 and max(values[:-1]) < 100
