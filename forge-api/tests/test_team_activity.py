"""Phase 6: workspace activity feed (GET /workspaces/{id}/activity): merged sources, pagination, isolation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import AppVersion, AuditLog, EngineeringTask, EngineeringTaskEvent, WorkflowRun
from app.services import team

API = "/api/v1"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _ws(client, name):
    res = client.post(f"{API}/workspaces", json={"name": name, "description": "d"})
    assert res.status_code == 201, res.text
    return res.json()


def _project(client, ws_id, name):
    res = client.post(f"{API}/workspaces/{ws_id}/projects", json={"name": name, "description": "d"})
    assert res.status_code == 201, res.text
    return res.json()


def _seed(sync_engine, project_id: str, actor: str, tag: str, start: datetime) -> None:
    """One finished run, one failed App Builder version and one engineering task event (finished states only, so no
    worker picks anything up), plus an audit row carrying fields members must never see."""
    pid, uid = uuid.UUID(project_id), uuid.UUID(actor)
    with Session(sync_engine) as s:
        s.add(WorkflowRun(project_id=pid, workflow_key=f"wf-{tag}", workflow_version="1", task=f"secret task {tag}",
                          status="completed", provider="mock", provider_simulated=True, created_by=uid,
                          created_at=start))
        s.add(AppVersion(project_id=pid, version=1, kind="generate", status="failed", stack="nextjs",
                         prompt=f"secret prompt {tag}", error=f"secret error {tag}", created_by=uid,
                         created_at=start + timedelta(seconds=1)))
        task = EngineeringTask(project_id=pid, title=f"Task {tag}", description="d", created_by=uid,
                               created_at=start + timedelta(seconds=2))
        s.add(task)
        s.flush()
        s.add(EngineeringTaskEvent(task_id=task.id, actor_id=uid, kind="plan_created",
                                   details={"plan_version": 1, "reason": f"secret reason {tag}"},
                                   created_at=start + timedelta(seconds=3)))
        ws_id = s.execute(text("SELECT workspace_id FROM projects WHERE id = :p"),
                          {"p": pid}).scalar_one()
        s.add(AuditLog(actor_id=uid, workspace_id=ws_id, action="appbuilder.approval", target_type="app_version",
                       target_id=str(pid), ip="203.0.113.9",
                       details={"decision": "approved", "note": f"secret note {tag}", "version": 1},
                       created_at=start + timedelta(seconds=4)))
        # Owner-only audit action (not a collaboration action): owners see it in the feed, editors/viewers never do.
        s.add(AuditLog(actor_id=uid, workspace_id=ws_id, action="execution.policy_update", target_type="project",
                       target_id=str(pid), created_at=start + timedelta(seconds=4, milliseconds=500)))
        s.add(AuditLog(actor_id=uid, workspace_id=ws_id, action="workspace.member_lookup_failed",
                       created_at=start + timedelta(seconds=5)))
        s.commit()


def _setup(user_a, user_b, sync_engine):
    ws = _ws(user_a, "Alpha")
    p = _project(user_a, ws["id"], "Alpha app")
    user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "viewer"})
    other = _ws(user_b, "Bravo")  # Bob's own workspace: Alice is not a member
    q = _project(user_b, other["id"], "Bravo app")
    alice = user_a.get(f"{API}/auth/me").json()["id"]
    bob = user_b.get(f"{API}/auth/me").json()["id"]
    _seed(sync_engine, p["id"], alice, "alpha", T0)
    _seed(sync_engine, q["id"], bob, "bravo", T0 + timedelta(minutes=1))
    return ws, other, p


def _all(client, ws_id, **params):
    items, cursor = [], None
    for _ in range(50):
        res = client.get(f"{API}/workspaces/{ws_id}/activity", params={**params, **({"cursor": cursor} if cursor else {})})
        assert res.status_code == 200, res.text
        body = res.json()
        items += body["items"]
        cursor = body["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("pagination did not end")


def test_feed_merges_every_source_for_this_workspace_only(user_a, user_b, sync_engine) -> None:
    ws, _other, p = _setup(user_a, user_b, sync_engine)
    res = user_b.get(f"{API}/workspaces/{ws['id']}/activity")  # Bob is a viewer here: members may read the feed
    assert res.status_code == 200, res.text
    body = res.json()
    items = body["items"]
    assert body["next_cursor"] is None
    sources = {i["source"] for i in items}
    assert sources == {"audit", "run", "engineering", "app"}
    run = next(i for i in items if i["source"] == "run")
    assert run["label"] == "wf-alpha" and run["status"] == "completed" and run["project"]["name"] == "Alpha app"
    assert run["actor"]["display_name"] == "Alice"
    app = next(i for i in items if i["source"] == "app")
    assert app["label"] == "v1" and app["status"] == "failed" and app["kind"] == "generate"
    eng = next(i for i in items if i["source"] == "engineering")
    assert eng["kind"] == "plan_created" and eng["label"] == "Task alpha" and eng["details"] == {"plan_version": 1}
    approval = next(i for i in items if i["kind"] == "appbuilder.approval")
    assert approval["details"] == {"decision": "approved", "version": 1}
    # Real audit rows written by the API are there too (workspace + project creation, member added).
    kinds = {i["kind"] for i in items}
    assert {"workspace.create", "project.create", "workspace.member_add"} <= kinds
    assert "workspace.member_lookup_failed" not in kinds
    # Nothing from Bob's other workspace, and no hidden fields.
    raw = res.text
    for leaked in ("bravo", "Bravo", "secret", "203.0.113.9", '"ip"', "note"):
        assert leaked not in raw, leaked
    # Newest first.
    stamps = [i["created_at"] for i in items]
    assert stamps == sorted(stamps, reverse=True)


def test_non_owners_see_only_collaboration_audit_actions(user_a, user_b, sync_engine) -> None:
    ws, _other, _p = _setup(user_a, user_b, sync_engine)
    owner_kinds = {i["kind"] for i in _all(user_a, ws["id"], source=["audit"])}
    viewer_kinds = {i["kind"] for i in _all(user_b, ws["id"], source=["audit"])}
    assert "execution.policy_update" in owner_kinds
    assert "execution.policy_update" not in viewer_kinds
    assert viewer_kinds <= set(team.MEMBER_AUDIT_ACTIONS)
    assert {"workspace.member_add", "project.create", "appbuilder.approval"} <= viewer_kinds
    # Promote Bob to editor: still not an owner, still the allow-list only.
    bob = user_b.get(f"{API}/auth/me").json()["id"]
    assert user_a.patch(f"{API}/workspaces/{ws['id']}/members/{bob}", json={"role": "editor"}).status_code == 200
    editor_kinds = {i["kind"] for i in _all(user_b, ws["id"], source=["audit"])}
    assert "execution.policy_update" not in editor_kinds and "workspace.member_role_change" in editor_kinds
    assert "workspace.member_lookup_failed" not in owner_kinds | editor_kinds


def test_pages_cover_the_feed_once_in_order(user_a, user_b, sync_engine) -> None:
    ws, _other, _p = _setup(user_a, user_b, sync_engine)
    whole = user_a.get(f"{API}/workspaces/{ws['id']}/activity", params={"limit": 100}).json()["items"]
    paged = _all(user_a, ws["id"], limit=2)
    assert [i["id"] for i in paged] == [i["id"] for i in whole]
    assert len({i["id"] for i in paged}) == len(paged) >= 7


def test_source_filter_and_bad_input(user_a, user_b, sync_engine) -> None:
    ws, _other, _p = _setup(user_a, user_b, sync_engine)
    runs = _all(user_a, ws["id"], source=["run", "app"])
    assert {i["source"] for i in runs} == {"run", "app"} and len(runs) == 2
    base = f"{API}/workspaces/{ws['id']}/activity"
    assert user_a.get(base, params={"cursor": "not-a-cursor"}).status_code == 422
    assert user_a.get(base, params={"limit": 101}).status_code == 422
    assert user_a.get(base, params={"source": "secrets"}).status_code == 422


def test_cursor_from_another_workspace_reveals_nothing(user_a, user_b, sync_engine) -> None:
    ws, other, _p = _setup(user_a, user_b, sync_engine)
    # Bob pages his own workspace, then replays that cursor against Alice's: only Alpha rows can come back.
    first = user_b.get(f"{API}/workspaces/{other['id']}/activity", params={"limit": 1}).json()
    assert first["next_cursor"]
    res = user_b.get(f"{API}/workspaces/{ws['id']}/activity", params={"cursor": first["next_cursor"]})
    assert res.status_code == 200 and "bravo" not in res.text.lower()
    # A non-member never sees the feed, whatever the cursor.
    assert user_a.get(f"{API}/workspaces/{other['id']}/activity").status_code == 404
