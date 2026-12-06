"""Client IP resolution: X-Forwarded-For is never trusted implicitly (Phase 3.1, audit finding 1)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api_helpers import CSRF, PASSWORD, register
from app.core.config import Settings
from app.main import create_app
from app.security.client_ip import resolve_client_ip

API = "/api/v1"


# --- pure policy ------------------------------------------------------------------------------

def test_forwarded_for_ignored_without_trusted_proxies() -> None:
    assert resolve_client_ip("127.0.0.1", "6.6.6.6", []) == "127.0.0.1"
    assert resolve_client_ip("198.51.100.4", "6.6.6.6, 7.7.7.7", []) == "198.51.100.4"


def test_forwarded_for_ignored_from_untrusted_peer() -> None:
    # A direct client pretending to be a proxy gains nothing.
    assert resolve_client_ip("198.51.100.4", "203.0.113.9", ["127.0.0.1"]) == "198.51.100.4"


def test_missing_or_empty_header_uses_peer() -> None:
    assert resolve_client_ip("127.0.0.1", None, ["127.0.0.1"]) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", "", ["127.0.0.1"]) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", " , ,", ["127.0.0.1"]) == "127.0.0.1"


def test_missing_peer_is_unknown() -> None:
    assert resolve_client_ip(None, "203.0.113.9", ["127.0.0.1"]) is None


def test_trusted_proxy_rightmost_untrusted_entry_wins() -> None:
    trusted = ["127.0.0.1", "10.0.0.0/8"]
    # Edge proxy appended the real client (203.0.113.9); anything to its left was client-supplied.
    assert resolve_client_ip("127.0.0.1", "6.6.6.6, 203.0.113.9", trusted) == "203.0.113.9"
    # Further trusted hops on the right are skipped.
    assert resolve_client_ip("127.0.0.1", "6.6.6.6, 203.0.113.9, 10.1.2.3, 10.4.5.6", trusted) == "203.0.113.9"
    assert resolve_client_ip("127.0.0.1", "203.0.113.9", trusted) == "203.0.113.9"


def test_malformed_entries_never_become_the_client_ip() -> None:
    trusted = ["127.0.0.1"]
    assert resolve_client_ip("127.0.0.1", "not-an-ip", trusted) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", "203.0.113.9, <script>", trusted) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", "x" * 500, trusted) == "127.0.0.1"


def test_ports_ipv6_and_mapped_addresses() -> None:
    trusted = ["127.0.0.1", "::1"]
    assert resolve_client_ip("127.0.0.1", "203.0.113.9:51234", trusted) == "203.0.113.9"
    assert resolve_client_ip("::1", "[2001:db8::7]:443", trusted) == "2001:db8::7"
    assert resolve_client_ip("::ffff:127.0.0.1", "203.0.113.9", trusted) == "203.0.113.9"


def test_all_hops_trusted_returns_leftmost() -> None:
    assert resolve_client_ip("127.0.0.1", "10.0.0.5, 10.0.0.6", ["127.0.0.1", "10.0.0.0/8"]) == "10.0.0.5"


def test_invalid_trusted_proxy_setting_rejected() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, trusted_proxies=["not-a-network"])


# --- through the API: audit log and login throttling -------------------------------------------

def _audited_ips(sync_engine, action: str) -> list[str | None]:
    with sync_engine.connect() as conn:
        return list(conn.execute(text("SELECT ip FROM audit_logs WHERE action = :a ORDER BY id"), {"a": action}).scalars())


def test_default_policy_records_peer_not_forged_header(settings, sync_engine) -> None:
    with TestClient(create_app(settings), headers=CSRF, client=("127.0.0.1", 50000)) as c:
        c.headers["X-Forwarded-For"] = "6.6.6.6"
        assert register(c, "peer@example.com").status_code == 201
    assert _audited_ips(sync_engine, "auth.register") == ["127.0.0.1"]


def test_trusted_proxy_records_forwarded_client(test_db_url, clean_db, sync_engine) -> None:
    settings = Settings(_env_file=None, env="test", database_url=test_db_url, trusted_proxies=["127.0.0.1"])
    with TestClient(create_app(settings), headers=CSRF, client=("127.0.0.1", 50000)) as c:
        c.headers["X-Forwarded-For"] = "6.6.6.6, 203.0.113.9"
        assert register(c, "edge@example.com").status_code == 201
    assert _audited_ips(sync_engine, "auth.register") == ["203.0.113.9"]


def test_rotating_forged_forwarded_for_cannot_bypass_ip_login_limit(test_db_url, clean_db) -> None:
    settings = Settings(_env_file=None, env="test", database_url=test_db_url, login_max_failures_per_ip=3)
    with TestClient(create_app(settings), headers=CSRF, client=("127.0.0.1", 50000)) as c:
        for i in range(3):
            c.headers["X-Forwarded-For"] = f"198.51.100.{i}"
            res = c.post(f"{API}/auth/login", json={"email": f"spray{i}@example.com", "password": "wrong-password-1"})
            assert res.status_code == 401
        c.headers["X-Forwarded-For"] = "198.51.100.99"
        res = c.post(f"{API}/auth/login", json={"email": "spray-next@example.com", "password": PASSWORD})
        assert res.status_code == 429 and int(res.headers["Retry-After"]) > 0
