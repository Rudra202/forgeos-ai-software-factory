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


# --- the ASGI server must not rewrite the client address (Phase 3.2 live finding) ----------------

def test_uvicorn_default_proxy_headers_would_defeat_the_policy() -> None:
    """Documents why every launch uses --no-proxy-headers: uvicorn's default trusts XFF from 127.0.0.1."""
    import asyncio

    from uvicorn.config import Config
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    assert Config(app="app.main:app").proxy_headers is True  # the dangerous default
    seen = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"]

    scope = {"type": "http", "client": ("127.0.0.1", 50000), "scheme": "http",
             "headers": [(b"x-forwarded-for", b"6.6.6.6")]}
    asyncio.run(ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")(scope, None, None))
    assert seen["client"][0] == "6.6.6.6"


def test_every_documented_api_launch_disables_uvicorn_proxy_headers() -> None:
    from app.core.config import REPO_ROOT

    sources = ["scripts/dev.ps1", "docs/operations.md", "forge-api/README.md", "forge-api/app/main.py", "README.md"]
    launches = []
    for rel in sources:
        for line in (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines():
            if "uvicorn app.main:app" in line:
                launches.append((rel, line))
    assert launches, "no uvicorn launch commands found"
    missing = [f"{rel}: {line.strip()}" for rel, line in launches if "--no-proxy-headers" not in line]
    assert not missing, missing
