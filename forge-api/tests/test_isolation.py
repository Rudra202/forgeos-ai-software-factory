"""Two-user tenant isolation, at the API and at the repository (query) layer."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.core.db import build_engine, build_sessionmaker
from app.repositories import tenancy as repo

API = "/api/v1"


@pytest.fixture
def two_tenants(user_a, user_b):
    ws_a = user_a.post(f"{API}/workspaces", json={"name": "A-space"}).json()
    p_a = user_a.post(f"{API}/workspaces/{ws_a['id']}/projects", json={"name": "A-proj"}).json()
    ws_b = user_b.post(f"{API}/workspaces", json={"name": "B-space"}).json()
    p_b = user_b.post(f"{API}/workspaces/{ws_b['id']}/projects", json={"name": "B-proj"}).json()
    return {"a": (user_a, ws_a, p_a), "b": (user_b, ws_b, p_b)}


@pytest.mark.parametrize("me,other", [("a", "b"), ("b", "a")])
def test_cannot_read_other_tenant(two_tenants, me, other) -> None:
    client, _, _ = two_tenants[me]
    _, ws, p = two_tenants[other]
    for path in (f"/workspaces/{ws['id']}", f"/workspaces/{ws['id']}/projects",
                 f"/workspaces/{ws['id']}/members", f"/workspaces/{ws['id']}/audit", f"/projects/{p['id']}"):
        res = client.get(f"{API}{path}")
        assert res.status_code == 404, path  # undiscoverable, not 403
    names = {w["name"] for w in client.get(f"{API}/workspaces").json()}
    assert ws["name"] not in names


@pytest.mark.parametrize("me,other", [("a", "b"), ("b", "a")])
def test_cannot_modify_other_tenant(two_tenants, me, other) -> None:
    client, _, _ = two_tenants[me]
    owner_client, ws, p = two_tenants[other]
    assert client.patch(f"{API}/workspaces/{ws['id']}", json={"name": "pwned"}).status_code == 404
    assert client.post(f"{API}/workspaces/{ws['id']}/projects", json={"name": "planted"}).status_code == 404
    assert client.patch(f"{API}/projects/{p['id']}", json={"name": "pwned"}).status_code == 404
    assert client.delete(f"{API}/projects/{p['id']}", params={"confirm": p["name"]}).status_code == 404
    assert client.post(f"{API}/workspaces/{ws['id']}/members",
                       json={"email": "alice@example.com" if me == "a" else "bob@example.com"}).status_code == 404
    # Owner's view is unchanged.
    assert owner_client.get(f"{API}/projects/{p['id']}").json()["name"] == p["name"]
    assert owner_client.get(f"{API}/workspaces/{ws['id']}").json()["name"] == ws["name"]


def test_cannot_move_project_or_change_owner_via_request_ids(two_tenants) -> None:
    client_a, ws_a, p_a = two_tenants["a"]
    _, ws_b, _ = two_tenants["b"]
    b_user_id = two_tenants["b"][0].get(f"{API}/auth/me").json()["id"]
    # Smuggled fields are rejected outright, not silently ignored.
    assert client_a.patch(f"{API}/projects/{p_a['id']}", json={"workspace_id": ws_b["id"]}).status_code == 422
    assert client_a.patch(f"{API}/workspaces/{ws_a['id']}", json={"owner_id": b_user_id}).status_code == 422
    assert client_a.post(f"{API}/workspaces", json={"name": "x", "owner_id": b_user_id}).status_code == 422
    assert client_a.post(f"{API}/workspaces/{ws_a['id']}/projects",
                         json={"name": "y", "workspace_id": ws_b["id"]}).status_code == 422
    assert client_a.get(f"{API}/projects/{p_a['id']}").json()["workspace_id"] == ws_a["id"]


def test_random_ids_are_not_found(user_a) -> None:
    rid = uuid.uuid4()
    assert user_a.get(f"{API}/workspaces/{rid}").status_code == 404
    assert user_a.get(f"{API}/projects/{rid}").status_code == 404


def test_repository_layer_scopes_by_membership(two_tenants, test_db_url, sync_engine) -> None:
    with sync_engine.connect() as conn:
        ids = dict(conn.execute(text("SELECT email, id FROM users")).all())
    alice, bob = ids["alice@example.com"], ids["bob@example.com"]
    ws_a, p_a = uuid.UUID(two_tenants["a"][1]["id"]), uuid.UUID(two_tenants["a"][2]["id"])
    ws_b, p_b = uuid.UUID(two_tenants["b"][1]["id"]), uuid.UUID(two_tenants["b"][2]["id"])

    async def check() -> None:
        engine = build_engine(test_db_url)
        try:
            async with build_sessionmaker(engine)() as db:
                assert await repo.get_workspace_for_user(db, alice, ws_a) is not None
                assert await repo.get_workspace_for_user(db, alice, ws_b) is None
                assert await repo.get_project_for_user(db, alice, p_b) is None
                assert await repo.get_project_for_user(db, bob, p_a) is None
                assert await repo.list_projects_for_user(db, alice, ws_b) == []
                assert [p.id for p in await repo.list_projects_for_user(db, bob, ws_b)] == [p_b]
                alice_ws = {w.id for w, _, _ in await repo.list_workspaces_for_user(db, alice)}
                assert ws_a in alice_ws and ws_b not in alice_ws
        finally:
            await engine.dispose()

    asyncio.run(check())
