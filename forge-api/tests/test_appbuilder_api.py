"""App Builder API: prompt-to-app journey, modification, restore, ZIP export, isolation and failure handling.

No network: "real AI" is a scripted provider marked simulated=False, injected into the worker. Since App Builder 2.0
each build runs the agent pipeline: call 1 is understand+plan, call 2 generate, call 3 review (``Scripted`` answers
with an empty review once its script is used up), and an improve call only follows error findings.
"""

from __future__ import annotations

import io
import json
import time
import zipfile

import pytest
from forge_control.providers import Completion, LLMProvider, ProviderError

API = "/api/v1"


class Scripted(LLMProvider):
    name = "anthropic"
    model = "claude-test"

    def __init__(self, *answers, default='{"findings": []}'):
        self.answers = list(answers)
        self.default = default
        self.calls = []

    def complete(self, request):
        self.calls.append(request)
        answer = self.answers.pop(0) if self.answers else self.default
        if isinstance(answer, Exception):
            raise answer
        return Completion(text=answer, provider="anthropic", model=self.model, usage={"output_tokens": 10})


def answer(files: dict[str, str], delete=(), summary="Done"):
    return json.dumps({"summary": summary, "files": [{"path": p, "content": c} for p, c in files.items()],
                       "delete": list(delete)})


def understanding(paths=("package.json", "app/page.tsx", "app/layout.tsx")):
    return json.dumps({"purpose": "A todo list", "requirements": [{"kind": "functional", "text": "List todos"}],
                       "pages": [{"route": "/", "purpose": "home"}],
                       "plan": {"summary": "One page app", "files": [{"path": p, "purpose": "x"} for p in paths],
                                "decisions": ["App Router"], "tasks": []}})


def contents(call) -> str:
    return "\n".join(m.content for m in call.messages)


APP = {"package.json": '{"name": "todo", "scripts": {"dev": "next dev", "build": "next build"}, '
                       '"dependencies": {"next": "15.0.0", "react": "19.0.0", "react-dom": "19.0.0"}}', "app/page.tsx": "export default function Page() { return <h1>Todo</h1>; }",
       "app/layout.tsx": "export default function L({children}) { return children; }", "README.md": "# Todo"}


def workspace(client, name="WS"):
    res = client.post(f"{API}/workspaces", json={"name": name, "description": ""})
    assert res.status_code == 201, res.text
    return res.json()


def create(client, ws_id, name="Todo", prompt="A todo list app with filters"):
    return client.post(f"{API}/app-builder/apps", json={"workspace_id": ws_id, "name": name, "prompt": prompt})


def wait(client, project_id, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app = client.get(f"{API}/projects/{project_id}/app").json()
        if app["active_version"] is None:
            return app
        time.sleep(0.05)
    raise AssertionError("build did not finish")


def use_provider(app, provider):
    worker = app.state.appbuilder_worker
    worker.provider, worker.simulated = provider, False


def test_status_reports_demo_mode_without_key(user_a):
    s = user_a.get(f"{API}/app-builder/status").json()
    assert s["mode"] == "demo" and s["provider"] == "demo" and s["model"] is None
    assert "DEMO MODE" in s["configuration_message"] and "FORGE_LLM_API_KEY" in s["configuration_message"]
    assert s["preview_available"] is False and "sandbox" in s["preview_message"]
    assert s["stack"] == "nextjs-react-typescript"


def test_requires_authentication(make_client):
    anon = make_client()
    assert anon.get(f"{API}/app-builder/status").status_code == 401
    assert anon.get(f"{API}/app-builder/apps").status_code == 401


def test_demo_journey_is_labelled(user_a):
    ws = workspace(user_a)
    res = create(user_a, ws["id"])
    assert res.status_code == 201, res.text
    body = res.json()
    pid = body["project"]["id"]
    assert body["version"]["version"] == 1 and body["version"]["kind"] == "generate"
    # Persisted through the existing project infrastructure.
    assert user_a.get(f"{API}/projects/{pid}").json()["name"] == "Todo"
    app = wait(user_a, pid)
    assert app["current_version"] == 1
    v1 = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert v1["status"] == "succeeded" and v1["simulated"] is True and v1["provider"] == "demo"
    assert v1["summary"].startswith("[DEMO]")
    files = {f["path"]: f["content"] for f in v1["files"]}
    assert "DEMO MODE" in files["app/page.tsx"] and "package.json" in files
    # Modification in demo mode is recorded, labelled and versioned.
    res = user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "Add a dark mode", "base_version": 1})
    assert res.status_code == 202 and res.json()["kind"] == "modify"
    wait(user_a, pid)
    v2 = user_a.get(f"{API}/projects/{pid}/app/versions/2").json()
    assert v2["simulated"] and v2["changed_paths"] == ["app/changes.json"] and v2["base_version"] == 1
    listed = user_a.get(f"{API}/app-builder/apps").json()
    assert [a["project"]["id"] for a in listed] == [pid] and listed[0]["latest"]["version"] == 2


def test_real_generation_modification_restore_and_zip(app, user_a):
    provider = Scripted(understanding(), answer(APP, summary="Built a todo app"), '{"findings": []}',
                        understanding(), answer({"app/page.tsx": "export default function Page() { return <h1>Blue</h1>; }",
                                                 "components/Item.tsx": "export const Item = () => null;"},
                                                delete=["README.md"], summary="Made it blue"))
    use_provider(app, provider)
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    wait(user_a, pid)
    v1 = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert v1["status"] == "succeeded" and v1["simulated"] is False
    assert v1["provider"] == "anthropic" and v1["model"] == "claude-test" and v1["summary"] == "Built a todo app"
    assert "A todo list app with filters" in contents(provider.calls[0])
    assert len(provider.calls) == 3  # understand+plan, generate, review (no error findings, so no improve call)

    assert user_a.post(f"{API}/projects/{pid}/app/versions",
                       json={"prompt": "Make it blue", "base_version": 1}).status_code == 202
    app_state = wait(user_a, pid)
    assert app_state["current_version"] == 2
    # The modification was generated against the saved version 1 (its files were sent with the generate call).
    generate = provider.calls[4]
    assert "Make it blue" in contents(generate) and "version 1" in contents(generate)
    assert "Todo</h1>" in contents(generate)
    v2_summary = app_state["versions"][0]
    assert v2_summary["stage"] == "ready" and v2_summary["progress"] == 100 and v2_summary["model_calls"] == 3
    v2 = user_a.get(f"{API}/projects/{pid}/app/versions/2").json()
    assert v2["changed_paths"] == ["app/page.tsx", "components/Item.tsx"] and v2["deleted_paths"] == ["README.md"]
    assert "README.md" not in {f["path"] for f in v2["files"]}
    # History preserved: version 1 is unchanged.
    assert {f["path"] for f in user_a.get(f"{API}/projects/{pid}/app/versions/1").json()["files"]} == set(APP)

    # Stale base is refused instead of overwriting newer work.
    stale = user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "Another change", "base_version": 1})
    assert stale.status_code == 409 and "current version is 2" in stale.json()["detail"]

    # Restore creates a new version with version 1's files.
    res = user_a.post(f"{API}/projects/{pid}/app/versions/1/restore", json={"base_version": 2})
    assert res.status_code == 201 and res.json()["version"] == 3 and res.json()["kind"] == "restore"
    v3 = user_a.get(f"{API}/projects/{pid}/app/versions/3").json()
    assert {f["path"]: f["content"] for f in v3["files"]} == APP and v3["deleted_paths"] == ["components/Item.tsx"]
    assert user_a.post(f"{API}/projects/{pid}/app/versions/1/restore", json={"base_version": 2}).status_code == 409

    # ZIP export: regular files under one root folder, exact contents.
    res = user_a.get(f"{API}/projects/{pid}/app/versions/2/download")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    assert 'filename="todo-v2.zip"' in res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        names = zf.namelist()
        assert sorted(names) == sorted(f"todo-v2/{p}" for p in ["package.json", "app/page.tsx", "app/layout.tsx",
                                                                 "components/Item.tsx"])
        for info in zf.infolist():
            assert (info.external_attr >> 16) == 0o100644 and not info.filename.startswith("/") and ".." not in info.filename
        assert zf.read("todo-v2/app/page.tsx").decode() == "export default function Page() { return <h1>Blue</h1>; }"


def test_provider_failure_is_reported_not_faked(app, user_a):
    use_provider(app, Scripted(ProviderError("Anthropic authentication failed (check FORGE_LLM_API_KEY)", kind="auth")))
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    app_state = wait(user_a, pid)
    assert app_state["current_version"] is None
    v1 = app_state["versions"][0]
    assert v1["status"] == "failed" and "authentication failed" in v1["error"] and "(auth)" in v1["error"]
    assert user_a.get(f"{API}/projects/{pid}/app/versions/1").json()["files"] == []
    assert user_a.get(f"{API}/projects/{pid}/app/versions/1/download").status_code == 409
    # With no successful version the next request is a fresh generation.
    use_provider(app, Scripted(understanding(), answer(APP)))
    res = user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "Try again please"})
    assert res.status_code == 202 and res.json()["kind"] == "generate"
    assert wait(user_a, pid)["current_version"] == 2


@pytest.mark.parametrize("bad", [
    "this is not json",
    answer({"../../etc/passwd": "x", **APP}),
    answer({"/abs.ts": "x", **APP}),
    answer({".env": "SECRET=1", **APP}),
    answer({"app/page.tsx": "only page"}),  # missing package.json
])
def test_malformed_or_unsafe_output_is_rejected(app, user_a, bad):
    use_provider(app, Scripted(understanding(), bad))
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    v1 = wait(user_a, pid)["versions"][0]
    assert v1["status"] == "failed" and "nothing was saved" in v1["error"].lower()


def test_workspace_isolation_and_roles(app, user_a, user_b):
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    wait(user_a, pid)
    # A non-member cannot discover, read, modify, restore or download.
    assert user_b.get(f"{API}/projects/{pid}/app").status_code == 404
    assert user_b.get(f"{API}/projects/{pid}/app/versions/1").status_code == 404
    assert user_b.get(f"{API}/projects/{pid}/app/versions/1/download").status_code == 404
    assert user_b.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "hijack it", "base_version": 1}).status_code == 404
    assert user_b.post(f"{API}/projects/{pid}/app/versions/1/restore", json={"base_version": 1}).status_code == 404
    assert create(user_b, ws["id"]).status_code == 404
    assert user_b.get(f"{API}/app-builder/apps").json() == []
    # A viewer can read and download but not change.
    assert user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "viewer"}).status_code == 201
    assert user_b.get(f"{API}/projects/{pid}/app").json()["project"]["role"] == "viewer"
    assert user_b.get(f"{API}/projects/{pid}/app/versions/1/download").status_code == 200
    assert user_b.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "change it", "base_version": 1}).status_code == 403
    assert create(user_b, ws["id"]).status_code == 403


def test_archived_projects_are_read_only(user_a):
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    wait(user_a, pid)
    assert user_a.patch(f"{API}/projects/{pid}", json={"status": "archived"}).status_code == 200
    res = user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "change it", "base_version": 1})
    assert res.status_code == 409
    assert user_a.get(f"{API}/projects/{pid}/app/versions/1/download").status_code == 200


def test_one_build_at_a_time_and_validation(app, user_a):
    worker = app.state.appbuilder_worker
    worker.stop()  # keep the build queued
    ws = workspace(user_a)
    pid = create(user_a, ws["id"]).json()["project"]["id"]
    res = user_a.post(f"{API}/projects/{pid}/app/versions", json={"prompt": "another change"})
    assert res.status_code == 409 and "still being built" in res.json()["detail"]
    assert create(user_a, ws["id"], name="", prompt="A todo list app").status_code == 422
    assert create(user_a, ws["id"], name="Short", prompt="tiny").status_code == 422
    assert create(user_a, ws["id"], name="Long", prompt="x" * 8001).status_code == 422
    assert create(user_a, ws["id"], name="Todo").status_code == 409  # duplicate project name in workspace
    worker.start()
    assert wait(user_a, pid)["current_version"] == 1


def test_mutations_require_csrf_header(make_client, user_a):
    ws = workspace(user_a)
    raw = make_client()
    raw.headers.pop("X-Forge-Request", None)
    raw.cookies = user_a.cookies
    res = raw.post(f"{API}/app-builder/apps", json={"workspace_id": ws["id"], "name": "X", "prompt": "A todo list app"})
    assert res.status_code == 403


def test_rate_limit(app, user_a, settings):
    settings.app_builder_max_requests_per_hour = 1
    ws = workspace(user_a)
    assert create(user_a, ws["id"], name="One").status_code == 201
    res = create(user_a, ws["id"], name="Two")
    assert res.status_code == 429 and "Retry-After" in res.headers
