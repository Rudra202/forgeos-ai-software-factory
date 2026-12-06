"""Registration throttling and member-lookup enumeration limits (Phase 3.1, audit findings 3 and 5)."""

import threading

from fastapi.testclient import TestClient
from sqlalchemy import text

from api_helpers import CSRF, register
from app.core.config import Settings
from app.main import create_app
from app.services.auth import REGISTRATION_THROTTLED
from app.services.tenancy import MEMBER_NOT_ADDED

API = "/api/v1"


def _app(test_db_url, **overrides):
    return create_app(Settings(_env_file=None, env="test", database_url=test_db_url, **overrides))


def _client(app, ip="198.51.100.1") -> TestClient:
    return TestClient(app, headers=CSRF, client=(ip, 50000))


def _assert_throttled(res) -> None:
    assert res.status_code == 429, res.text
    assert res.json() == {"detail": REGISTRATION_THROTTLED}
    assert int(res.headers["Retry-After"]) > 0


def _user_count(sync_engine) -> int:
    with sync_engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM users")).scalar_one()


# --- registration ------------------------------------------------------------------------------

def test_registration_limited_per_ip(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url, register_max_per_ip=2)
    with _client(app, "198.51.100.1") as a, _client(app, "198.51.100.2") as b:
        assert register(a, "r1@example.com").status_code == 201
        assert register(a, "r2@example.com").status_code == 201
        _assert_throttled(register(a, "r3@example.com"))
        assert register(b, "r4@example.com").status_code == 201  # another client is unaffected
    assert _user_count(sync_engine) == 3


def test_refused_registrations_count_towards_the_limit(test_db_url, clean_db) -> None:
    app = _app(test_db_url, register_max_per_ip=2)
    with _client(app) as c:
        assert register(c, "dup@example.com").status_code == 201
        assert register(c, "dup@example.com").status_code == 409  # probing an existing email costs an attempt
        _assert_throttled(register(c, "fresh@example.com"))


def test_global_registration_limit_across_ips(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url, register_max_global=2)
    for i, ip in enumerate(("198.51.100.1", "198.51.100.2")):
        with _client(app, ip) as c:
            assert register(c, f"g{i}@example.com").status_code == 201
    with _client(app, "198.51.100.3") as c:
        _assert_throttled(register(c, "g3@example.com"))
    assert _user_count(sync_engine) == 2


def test_registration_limit_resets_after_window(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url, register_max_per_ip=1, register_window_seconds=600)
    with _client(app) as c:
        assert register(c, "w1@example.com").status_code == 201
        _assert_throttled(register(c, "w2@example.com"))
        with sync_engine.begin() as conn:  # the earlier attempt falls out of the window
            conn.execute(text("UPDATE audit_logs SET created_at = now() - interval '11 minutes'"))
        assert register(c, "w2@example.com").status_code == 201


def test_concurrent_registrations_cannot_exceed_the_limit(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url, register_max_per_ip=3)
    barrier, codes, errors = threading.Barrier(8), [], []
    with _client(app) as c:
        def attempt(i: int) -> None:
            try:
                barrier.wait(10)
                codes.append(register(c, f"race{i}@example.com").status_code)
            except Exception as exc:  # noqa: BLE001 - surfaced below
                errors.append(repr(exc))

        threads = [threading.Thread(target=attempt, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
    assert not errors, errors
    assert sorted(codes) == [201] * 3 + [429] * 5
    assert _user_count(sync_engine) == 3


def test_throttled_attempts_are_not_recorded(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url, register_max_per_ip=1)
    with _client(app) as c:
        assert register(c, "a1@example.com").status_code == 201
        for i in range(3):
            _assert_throttled(register(c, f"blocked{i}@example.com"))
    with sync_engine.connect() as conn:
        actions = list(conn.execute(text("SELECT action FROM audit_logs WHERE action LIKE 'auth.register%'")).scalars())
    assert actions == ["auth.register"]  # a blocked client can't extend its own lockout


# --- member lookups (account enumeration) ------------------------------------------------------

def test_member_lookup_is_generic_and_limited(test_db_url, clean_db) -> None:
    app = _app(test_db_url, member_lookup_max_failures=2)
    with _client(app, "198.51.100.1") as owner, _client(app, "198.51.100.2") as other:
        assert register(owner, "owner@example.com").status_code == 201
        assert register(other, "member@example.com").status_code == 201
        ws = owner.post(f"{API}/workspaces", json={"name": "Probe"}).json()
        url = f"{API}/workspaces/{ws['id']}/members"

        for i in range(2):
            res = owner.post(url, json={"email": f"nobody{i}@example.com"})
            assert res.status_code == 404 and res.json()["detail"] == MEMBER_NOT_ADDED
        res = owner.post(url, json={"email": "nobody9@example.com"})
        assert res.status_code == 429 and int(res.headers["Retry-After"]) > 0
        # While limited, lookups of registered emails are refused too, so the limit can't be side-stepped.
        assert owner.post(url, json={"email": "member@example.com"}).status_code == 429
        # Other users are unaffected.
        ws2 = other.post(f"{API}/workspaces", json={"name": "Other"}).json()
        assert other.post(f"{API}/workspaces/{ws2['id']}/members",
                          json={"email": "owner@example.com"}).status_code == 201


def test_member_lookup_failure_does_not_store_the_email(test_db_url, clean_db, sync_engine) -> None:
    app = _app(test_db_url)
    with _client(app) as owner:
        register(owner, "owner2@example.com")
        ws = owner.post(f"{API}/workspaces", json={"name": "Probe"}).json()
        owner.post(f"{API}/workspaces/{ws['id']}/members", json={"email": "secret-target@example.com"})
    with sync_engine.connect() as conn:
        dump = conn.execute(text("SELECT string_agg(details::text || coalesce(target_id, ''), ' ') FROM audit_logs"
                                 " WHERE action = 'workspace.member_lookup_failed'")).scalar_one()
    assert dump is not None and "secret-target" not in dump
