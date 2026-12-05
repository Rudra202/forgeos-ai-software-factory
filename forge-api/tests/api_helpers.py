"""Shared helpers for forge-api tests (importable via pytest `pythonpath`)."""

from __future__ import annotations

CSRF = {"X-Forge-Request": "1"}
PASSWORD = "correct-horse-battery"


def register(client, email: str, name: str = "Dev", password: str = PASSWORD):
    return client.post("/api/v1/auth/register", json={"email": email, "password": password, "display_name": name})
