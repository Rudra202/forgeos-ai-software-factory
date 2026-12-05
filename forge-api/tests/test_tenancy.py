"""Workspace / project CRUD, roles, membership and audit."""

from sqlalchemy import text

from api_helpers import register

API = "/api/v1"


def _ws(client, name="Team"):
    res = client.post(f"{API}/workspaces", json={"name": name, "description": "d"})
    assert res.status_code == 201, res.text
    return res.json()


def _project(client, ws_id, name="Svc"):
    res = client.post(f"{API}/workspaces/{ws_id}/projects", json={"name": name, "description": "desc"})
    assert res.status_code == 201, res.text
    return res.json()


def test_workspace_crud(user_a) -> None:
    ws = _ws(user_a, "  Platform  ")
    assert ws["name"] == "Platform" and ws["role"] == "owner"
    listed = user_a.get(f"{API}/workspaces").json()
    assert {w["name"] for w in listed} == {"Alice's workspace", "Platform"}
    got = user_a.get(f"{API}/workspaces/{ws['id']}").json()
    assert got["id"] == ws["id"]
    upd = user_a.patch(f"{API}/workspaces/{ws['id']}", json={"name": "Platform 2"})
    assert upd.status_code == 200 and upd.json()["name"] == "Platform 2"


def test_workspace_validation(user_a) -> None:
    assert user_a.post(f"{API}/workspaces", json={"name": ""}).status_code == 422
    assert user_a.post(f"{API}/workspaces", json={"name": "x" * 101}).status_code == 422
    assert user_a.get(f"{API}/workspaces/not-a-uuid").status_code == 422


def test_project_crud(user_a) -> None:
    ws = _ws(user_a)
    p = _project(user_a, ws["id"])
    assert p["status"] == "active" and p["workspace_id"] == ws["id"]
    assert [x["id"] for x in user_a.get(f"{API}/workspaces/{ws['id']}/projects").json()] == [p["id"]]
    assert user_a.get(f"{API}/projects/{p['id']}").json()["name"] == "Svc"
    upd = user_a.patch(f"{API}/projects/{p['id']}", json={"status": "archived", "description": "new"})
    assert upd.json()["status"] == "archived" and upd.json()["description"] == "new"
    assert user_a.patch(f"{API}/projects/{p['id']}", json={"status": "deleted"}).status_code == 422
    assert user_a.get(f"{API}/workspaces").json()[-1]["project_count"] == 1


def test_duplicate_project_name_in_workspace_conflicts(user_a) -> None:
    ws = _ws(user_a)
    _project(user_a, ws["id"], "Same")
    res = user_a.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": "Same"})
    assert res.status_code == 409


def test_project_delete_requires_matching_confirmation(user_a) -> None:
    ws = _ws(user_a)
    p = _project(user_a, ws["id"], "Doomed")
    assert user_a.delete(f"{API}/projects/{p['id']}", params={"confirm": "wrong"}).status_code == 409
    assert user_a.delete(f"{API}/projects/{p['id']}").status_code == 422
    assert user_a.delete(f"{API}/projects/{p['id']}", params={"confirm": "Doomed"}).status_code == 204
    assert user_a.get(f"{API}/projects/{p['id']}").status_code == 404


def test_member_roles_enforced(user_a, user_b) -> None:
    ws = _ws(user_a)
    p = _project(user_a, ws["id"])
    # Add Bob as viewer.
    res = user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "viewer"})
    assert res.status_code == 201
    # Viewer can read but not write.
    assert user_b.get(f"{API}/projects/{p['id']}").status_code == 200
    assert user_b.patch(f"{API}/projects/{p['id']}", json={"name": "hack"}).status_code == 403
    assert user_b.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": "x"}).status_code == 403
    assert user_b.patch(f"{API}/workspaces/{ws['id']}", json={"name": "hack"}).status_code == 403
    assert user_b.post(f"{API}/workspaces/{ws['id']}/members",
                       json={"email": "alice@example.com", "role": "editor"}).status_code == 403
    assert user_b.get(f"{API}/workspaces/{ws['id']}/audit").status_code == 403


def test_editor_can_edit_but_not_delete_or_manage(user_a, user_b) -> None:
    ws = _ws(user_a)
    p = _project(user_a, ws["id"])
    user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "editor"})
    assert user_b.patch(f"{API}/projects/{p['id']}", json={"description": "edited"}).status_code == 200
    assert user_b.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": "Bobs"}).status_code == 201
    assert user_b.delete(f"{API}/projects/{p['id']}", params={"confirm": p["name"]}).status_code == 403


def test_owner_role_cannot_be_granted_and_owner_cannot_be_removed(user_a, user_b) -> None:
    ws = _ws(user_a)
    res = user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "owner"})
    assert res.status_code == 422
    me = user_a.get(f"{API}/auth/me").json()
    assert user_a.delete(f"{API}/workspaces/{ws['id']}/members/{me['id']}").status_code == 409


def test_member_listing_removal_and_self_leave(user_a, user_b) -> None:
    ws = _ws(user_a)
    user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com", "role": "viewer"})
    members = user_b.get(f"{API}/workspaces/{ws['id']}/members").json()
    assert {m["email"] for m in members} == {"alice@example.com", "bob@example.com"}
    assert all("password_hash" not in m for m in members)
    bob_id = user_b.get(f"{API}/auth/me").json()["id"]
    assert user_b.delete(f"{API}/workspaces/{ws['id']}/members/{bob_id}").status_code == 204  # leave
    assert user_b.get(f"{API}/workspaces/{ws['id']}").status_code == 404


def test_add_member_errors(user_a, user_b) -> None:
    ws = _ws(user_a)
    assert user_a.post(f"{API}/workspaces/{ws['id']}/members",
                       json={"email": "ghost@example.com"}).status_code == 404
    user_a.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "bob@example.com"})
    assert user_a.post(f"{API}/workspaces/{ws['id']}/members",
                       json={"email": "bob@example.com"}).status_code == 409


def test_audit_log_records_state_changes(user_a, sync_engine) -> None:
    ws = _ws(user_a)
    p = _project(user_a, ws["id"], "Audited")
    user_a.patch(f"{API}/projects/{p['id']}", json={"description": "x"})
    user_a.delete(f"{API}/projects/{p['id']}", params={"confirm": "Audited"})
    entries = user_a.get(f"{API}/workspaces/{ws['id']}/audit").json()
    actions = [e["action"] for e in entries]
    assert actions == ["project.delete", "project.update", "project.create", "workspace.create"]
    assert entries[0]["target_id"] == p["id"] and entries[0]["details"]["name"] == "Audited"
    with sync_engine.connect() as conn:
        global_actions = set(conn.execute(text("SELECT action FROM audit_logs")).scalars())
    assert {"auth.register", "workspace.create"} <= global_actions


def test_failed_login_is_audited(make_client, sync_engine) -> None:
    register(make_client(), "aud@example.com")
    make_client().post(f"{API}/auth/login", json={"email": "aud@example.com", "password": "bad-password"})
    with sync_engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'auth.login_failed'")).scalar_one()
    assert n == 1


def test_unauthenticated_access_rejected(make_client) -> None:
    c = make_client()
    for path in ("/workspaces", "/agents", "/workflows", "/platform"):
        assert c.get(f"{API}{path}").status_code == 401
