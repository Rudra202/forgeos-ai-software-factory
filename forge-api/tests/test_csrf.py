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
