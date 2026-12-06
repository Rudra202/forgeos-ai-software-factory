from sqlalchemy import text

from api_helpers import PASSWORD, register

API = "/api/v1"


def test_register_sets_httponly_session_cookie_and_returns_safe_user(make_client) -> None:
    c = make_client()
    res = register(c, "Dev@Example.com ", "Dev")
    assert res.status_code == 201
    body = res.json()
    assert body["email"] == "dev@example.com"
    assert set(body) == {"id", "email", "display_name", "created_at"}  # no hashes leak
    cookie = res.headers["set-cookie"]
    assert "forge_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Secure" not in cookie  # dev/test only; production sets Secure (see test below)
    assert c.get(f"{API}/auth/me").json()["email"] == "dev@example.com"


def test_register_creates_personal_workspace(make_client) -> None:
    c = make_client()
    register(c, "dev@example.com", "Dev")
    workspaces = c.get(f"{API}/workspaces").json()
    assert len(workspaces) == 1 and workspaces[0]["role"] == "owner"


def test_duplicate_registration_rejected_case_insensitively(make_client) -> None:
    assert register(make_client(), "dup@example.com").status_code == 201
    res = register(make_client(), "DUP@example.com")
    assert res.status_code == 409


def test_register_validation(make_client) -> None:
    c = make_client()
    assert register(c, "not-an-email").status_code == 422
    assert register(c, "short@example.com", password="short").status_code == 422
    assert register(c, "long@example.com", password="x" * 129).status_code == 422
    res = c.post(f"{API}/auth/register", json={"email": "x@example.com", "password": PASSWORD,
                                                "display_name": "X", "is_admin": True})
    assert res.status_code == 422  # unknown fields rejected


def test_password_is_stored_as_argon2id(make_client, sync_engine) -> None:
    register(make_client(), "hash@example.com")
    with sync_engine.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM users")).scalar_one()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


def test_login_valid_and_invalid(make_client) -> None:
    register(make_client(), "login@example.com")
    c = make_client()
    assert c.get(f"{API}/auth/me").status_code == 401
    bad = c.post(f"{API}/auth/login", json={"email": "login@example.com", "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Invalid email or password"
    unknown = c.post(f"{API}/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"})
    assert unknown.status_code == 401 and unknown.json()["detail"] == bad.json()["detail"]
    ok = c.post(f"{API}/auth/login", json={"email": "LOGIN@example.com", "password": PASSWORD})
    assert ok.status_code == 200
    assert c.get(f"{API}/auth/me").status_code == 200


def test_session_token_stored_only_as_hash(make_client, sync_engine) -> None:
    c = make_client()
    register(c, "tok@example.com")
    token = c.cookies.get("forge_session")
    with sync_engine.connect() as conn:
        hashes = conn.execute(text("SELECT token_hash FROM user_sessions")).scalars().all()
    assert token and token not in hashes and all(len(h) == 64 for h in hashes)


def test_logout_revokes_session(make_client) -> None:
    c = make_client()
    register(c, "out@example.com")
    stolen = c.cookies.get("forge_session")
    assert c.post(f"{API}/auth/logout").status_code == 204
    assert c.get(f"{API}/auth/me").status_code == 401
    # Replaying the old cookie value must not work either.
    replay = make_client()
    replay.cookies.set("forge_session", stolen)
    assert replay.get(f"{API}/auth/me").status_code == 401


def test_logout_all_revokes_every_session(make_client) -> None:
    first = make_client()
    register(first, "multi@example.com")
    second = make_client()
    second.post(f"{API}/auth/login", json={"email": "multi@example.com", "password": PASSWORD})
    assert second.get(f"{API}/auth/me").status_code == 200
    assert first.post(f"{API}/auth/logout-all").status_code == 204
    assert second.get(f"{API}/auth/me").status_code == 401
    assert first.get(f"{API}/auth/me").status_code == 401


def test_expired_session_rejected(make_client, sync_engine) -> None:
    c = make_client()
    register(c, "exp@example.com")
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE user_sessions SET expires_at = now() - interval '1 minute'"))
    assert c.get(f"{API}/auth/me").status_code == 401


def test_garbage_cookie_rejected(make_client) -> None:
    c = make_client()
    c.cookies.set("forge_session", "x" * 500)
    assert c.get(f"{API}/auth/me").status_code == 401


def test_login_rate_limited_after_repeated_failures(make_client) -> None:
    register(make_client(), "rl@example.com")
    c = make_client()
    for _ in range(5):  # settings fixture: login_max_failures=5
        assert c.post(f"{API}/auth/login", json={"email": "rl@example.com", "password": "nope-nope"}).status_code == 401
    limited = c.post(f"{API}/auth/login", json={"email": "rl@example.com", "password": PASSWORD})
    assert limited.status_code == 429  # even the correct password is refused while limited
    assert int(limited.headers["Retry-After"]) > 0


def test_production_cookie_is_secure_host_prefixed(test_db_url, clean_db) -> None:
    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(_env_file=None, env="production", database_url=test_db_url,
                        allowed_origins=["https://forge.example.com"])
    with TestClient(create_app(settings), base_url="https://testserver", headers={"X-Forge-Request": "1"}) as c:
        res = register(c, "prod@example.com")
    cookie = res.headers["set-cookie"]
    assert cookie.startswith("__Host-forge_session=") and "Secure" in cookie and "HttpOnly" in cookie
