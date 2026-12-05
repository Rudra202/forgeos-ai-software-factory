from fastapi.testclient import TestClient

from api_helpers import PASSWORD

API = "/api/v1"
BODY = {"email": "csrf@example.com", "password": PASSWORD, "display_name": "C"}


def test_mutation_without_csrf_header_rejected(app) -> None:
    with TestClient(app) as c:  # no default X-Forge-Request header
        res = c.post(f"{API}/auth/register", json=BODY)
    assert res.status_code == 403 and res.json()["detail"] == "Missing CSRF header"


def test_foreign_origin_rejected_even_with_header(app) -> None:
    with TestClient(app) as c:
        res = c.post(f"{API}/auth/register", json=BODY,
                     headers={"X-Forge-Request": "1", "Origin": "https://evil.example"})
    assert res.status_code == 403 and res.json()["detail"] == "Origin not allowed"


def test_foreign_referer_rejected_when_no_origin(app) -> None:
    with TestClient(app) as c:
        res = c.post(f"{API}/auth/register", json=BODY,
                     headers={"X-Forge-Request": "1", "Referer": "https://evil.example/page"})
    assert res.status_code == 403


def test_null_origin_rejected(app) -> None:
    with TestClient(app) as c:
        res = c.post(f"{API}/auth/register", json=BODY, headers={"X-Forge-Request": "1", "Origin": "null"})
    assert res.status_code == 403


def test_allowed_origin_accepted(app) -> None:
    with TestClient(app) as c:
        res = c.post(f"{API}/auth/register", json=BODY,
                     headers={"X-Forge-Request": "1", "Origin": "http://localhost:3000"})
    assert res.status_code == 201


def test_logout_requires_csrf_header(user_a) -> None:
    res = user_a.post(f"{API}/auth/logout", headers={"X-Forge-Request": "0"})
    assert res.status_code == 403
    assert user_a.get(f"{API}/auth/me").status_code == 200  # session untouched


def test_safe_methods_not_blocked(app) -> None:
    with TestClient(app) as c:
        assert c.get(f"{API}/health").status_code == 200


# --- rejected requests drain their body (no TCP reset instead of the 403 on Windows) -------------

import asyncio  # noqa: E402

from app.security.csrf import MAX_DRAIN_BYTES, CSRFMiddleware  # noqa: E402


def _call_middleware(headers: dict[str, str], chunks: list[bytes]):
    """Drive the middleware with raw ASGI messages; report what it read and sent."""
    queue = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
    state = {"received": 0, "sent": [], "inner_called": False}

    async def receive():
        state["received"] += 1
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message):
        state["sent"].append(message)

    async def inner(scope, receive, send):
        state["inner_called"] = True

    scope = {"type": "http", "method": "POST", "path": "/api/v1/auth/register",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(CSRFMiddleware(inner, ["http://localhost:3000"])(scope, receive, send))
    start = next((m for m in state["sent"] if m["type"] == "http.response.start"), None)
    response_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]} if start else {}
    return state, start, response_headers


def test_rejected_request_body_is_drained_before_403() -> None:
    state, start, headers = _call_middleware({}, [b"a" * 1000, b"b" * 1000, b"c" * 10])
    assert start["status"] == 403 and not state["inner_called"]
    assert state["received"] == 3  # every chunk read before answering
    assert "connection" not in headers


def test_oversized_rejected_body_drain_is_bounded_without_forcing_close() -> None:
    chunk = b"x" * (32 * 1024)
    state, start, headers = _call_middleware({"Origin": "https://evil.example"}, [chunk] * 10)
    assert start["status"] == 403 and not state["inner_called"]
    assert state["received"] == MAX_DRAIN_BYTES // len(chunk) + 1  # bounded: stopped just past the limit
    # Forcing a close with unread bytes is what produces the TCP reset; the server discards the rest itself.
    assert "connection" not in headers


def test_allowed_request_body_is_left_for_the_app() -> None:
    state, start, _ = _call_middleware({"X-Forge-Request": "1"}, [b"{}"])
    assert state["inner_called"] and state["received"] == 0 and start is None
