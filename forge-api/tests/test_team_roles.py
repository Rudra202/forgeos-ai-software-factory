"""Phase 6: member role changes (PATCH /workspaces/{id}/members/{member_id}) and tenant isolation of team endpoints."""

from __future__ import annotations

from sqlalchemy import text

from api_helpers import register

API = "/api/v1"


def _ws(client, name="Team"):
    res = client.post(f"{API}/workspaces", json={"name": name, "description": "d"})
    assert res.status_code == 201, res.text
    return res.json()


def _me(client) -> str:
    return client.get(f"{API}/auth/me").json()["id"]


def _add(owner, ws_id, email, role="viewer"):
    res = owner.post(f"{API}/workspaces/{ws_id}/members", json={"email": email, "role": role})
    assert res.status_code == 201, res.text
    return res.json()


def _role(client, ws_id, member_id, role):
    return client.patch(f"{API}/workspaces/{ws_id}/members/{member_id}", json={"role": role})


def test_owner_changes_a_role_and_it_is_audited(user_a, user_b, sync_engine) -> None:
    ws = _ws(user_a)
    bob = _add(user_a, ws["id"], "bob@example.com", "viewer")
    res = _role(user_a, ws["id"], bob["user_id"], "editor")
    assert res.status_code == 200, res.text
    assert res.json() == {**bob, "role": "editor"}
    members = {m["email"]: m["role"] for m in user_b.get(f"{API}/workspaces/{ws['id']}/members").json()}
    assert members == {"alice@example.com": "owner", "bob@example.com": "editor"}
    # The new role takes effect: an editor may create projects.
    assert user_b.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": "Bobs"}).status_code == 201
    # Unchanged role: 200, nothing recorded.
    assert _role(user_a, ws["id"], bob["user_id"], "editor").status_code == 200
    with sync_engine.connect() as conn:
        rows = conn.execute(text("SELECT details, target_id, ip FROM audit_logs WHERE action = "
                                 "'workspace.member_role_change' AND workspace_id = :w"), {"w": ws["id"]}).all()
    assert len(rows) == 1 and rows[0].details == {"from": "viewer", "to": "editor"}
    assert rows[0].target_id == bob["user_id"]


def test_only_owners_change_roles(user_a, user_b, make_client) -> None:
    ws = _ws(user_a)
    bob = _add(user_a, ws["id"], "bob@example.com", "editor")
    carol = make_client()
    assert register(carol, "carol@example.com", "Carol").status_code == 201
    carol_member = _add(user_a, ws["id"], "carol@example.com", "viewer")
    # Editor and viewer: 403 (they are members, so the workspace is not hidden from them).
    assert _role(user_b, ws["id"], carol_member["user_id"], "editor").status_code == 403
    assert _role(carol, ws["id"], bob["user_id"], "viewer").status_code == 403
    assert _role(carol, ws["id"], carol_member["user_id"], "editor").status_code == 403  # no self-promotion


def test_non_member_gets_404_on_every_team_endpoint(user_a, user_b) -> None:
    ws = _ws(user_a)
    alice = _me(user_a)
    for res in (user_b.get(f"{API}/workspaces/{ws['id']}/members"),
                user_b.get(f"{API}/workspaces/{ws['id']}/activity"),
                _role(user_b, ws["id"], alice, "viewer")):
        assert res.status_code == 404, res.text
        assert "alice" not in res.text.lower()


def test_owner_is_never_demoted_and_ownership_is_never_granted(user_a, user_b) -> None:
    ws = _ws(user_a)
    bob = _add(user_a, ws["id"], "bob@example.com")
    assert _role(user_a, ws["id"], _me(user_a), "editor").status_code == 409
    assert _role(user_a, ws["id"], bob["user_id"], "owner").status_code == 422
    assert _role(user_a, ws["id"], bob["user_id"], "admin").status_code == 422


def test_the_last_owner_cannot_be_demoted(user_a, user_b, sync_engine) -> None:
    ws = _ws(user_a)
    bob = _add(user_a, ws["id"], "bob@example.com")
    alice = _me(user_a)
    # Co-owners only exist through data (the API never grants ownership): make Bob the only owner row.
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE workspace_members SET role = 'owner' WHERE workspace_id = :w AND user_id = :u"),
                     {"w": ws["id"], "u": bob["user_id"]})
        conn.execute(text("UPDATE workspace_members SET role = 'editor' WHERE workspace_id = :w AND user_id = :u"),
                     {"w": ws["id"], "u": alice})
    res = _role(user_b, ws["id"], bob["user_id"], "editor")
    assert res.status_code == 409 and "at least one owner" in res.json()["detail"].lower()
    # With a second owner the demotion is allowed.
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE workspace_members SET role = 'owner' WHERE workspace_id = :w AND user_id = :u"),
                     {"w": ws["id"], "u": alice})
    assert _role(user_b, ws["id"], bob["user_id"], "editor").status_code == 200


def test_unknown_or_foreign_member_is_404(user_a, user_b) -> None:
    ws = _ws(user_a)
    other = _ws(user_b, "Bob's team")
    assert other["id"] != ws["id"]
    # Bob exists but is not a member of Alice's workspace.
    assert _role(user_a, ws["id"], _me(user_b), "editor").status_code == 404
    assert _role(user_a, ws["id"], "00000000-0000-0000-0000-000000000000", "editor").status_code == 404


def test_role_change_needs_authentication(make_client, user_a) -> None:
    ws = _ws(user_a)
    anon = make_client()
    assert _role(anon, ws["id"], _me(user_a), "viewer").status_code == 401
    assert anon.get(f"{API}/workspaces/{ws['id']}/activity").status_code == 401
