"""Offline readiness check for a real GitHub App configuration. Never contacts GitHub; never prints values.

    python -m uv run python scripts/github_readiness.py

Reports, for each required setting, only whether it is present and well-formed (key spec parses, private
key is a readable RSA PEM, callback URL is an allowed origin + /api/v1/github/callback, https in
production). Use it after following docs/github-integration.md#github-app-setup, before connecting.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "forge-api"))

from app.core.config import Settings  # noqa: E402
from app.security.credentials import CredentialError, parse_key_spec  # noqa: E402

REQUIRED = ("github_app_id", "github_app_slug", "github_client_id", "github_client_secret")


def check(settings: Settings, *, out=print) -> int:
    problems = 0

    def line(ok: bool, name: str, note: str = "") -> None:
        nonlocal problems
        problems += 0 if ok else 1
        out(f"{'OK     ' if ok else 'MISSING'} {name}{f' ({note})' if note else ''}")

    out(f"FORGE_GITHUB_PROVIDER = {settings.github_provider}")
    for name in REQUIRED:
        line(bool(getattr(settings, name)), f"FORGE_{name.upper()}")
    key = settings.credential_encryption_key
    try:
        key_ok = key is not None and bool(parse_key_spec(key.get_secret_value()))
        note = "parses as an AES-256 key spec" if key_ok else "not set"
    except CredentialError:
        key_ok, note = False, "set but invalid format"
    line(key_ok, "FORGE_CREDENTIAL_ENCRYPTION_KEY", note)
    pem_ok, pem_note = False, "not set"
    try:
        if settings.github_private_key is not None or settings.github_private_key_path is not None:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import rsa

            pem = (settings.github_private_key.get_secret_value().replace("\\n", "\n") if settings.github_private_key
                   else settings.github_private_key_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
            pem_ok = isinstance(serialization.load_pem_private_key(pem.encode(), password=None), rsa.RSAPrivateKey)
            pem_note = "readable RSA private key" if pem_ok else "not an RSA key"
    except (OSError, ValueError, TypeError):
        pem_note = "set but unreadable or not a PEM key"
    line(pem_ok, "FORGE_GITHUB_PRIVATE_KEY / _PATH", pem_note)
    line(bool(settings.github_webhook_secret), "FORGE_GITHUB_WEBHOOK_SECRET", "optional: enables push re-ingestion")
    problems -= 0 if settings.github_webhook_secret else 1  # optional: don't count it as a failure
    out(f"Callback URL to register on the App: {settings.github_callback()}")
    out(f"Webhook URL (if used): {settings.allowed_origins[0] if settings.allowed_origins else '<origin>'}/api/v1/github/webhook")
    for p in settings.github_problems() if settings.github_provider != "disabled" else []:
        out(f"PROBLEM {p}")
        problems += 1
    for p in settings.production_problems():
        out(f"PROBLEM {p}")
        problems += 1
    out("READY for a live connection attempt." if problems == 0 and settings.github_provider == "app"
        else "NOT READY: fix the items above (and set FORGE_GITHUB_PROVIDER=app).")
    return 0 if problems == 0 and settings.github_provider == "app" else 1


if __name__ == "__main__":
    sys.exit(check(Settings()))
