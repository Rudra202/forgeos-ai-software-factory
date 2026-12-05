"""CSRF defence for state-changing API requests.

Two independent checks on every non-safe method under ``/api/``:

1. ``X-Forge-Request: 1`` must be present. Browsers cannot attach custom headers to cross-site
   requests without a CORS preflight, and forge-api enables no CORS, so a forged form or fetch from
   another site cannot satisfy this.
2. If the browser sent ``Origin`` (or, failing that, ``Referer``), it must be in ``allowed_origins``.

Non-browser clients (tests, curl) send neither Origin nor Referer and pass check 2, but still need
the header. Session cookies are also ``SameSite=Lax``.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "x-forge-request"


def _origin_of(url: str) -> str | None:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


class CSRFMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: list[str]) -> None:
        self.app = app
        self.allowed = {o.rstrip("/") for o in allowed_origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        # ASGI header names are bytes; decode them, or every lookup below silently misses.
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        source = headers.get("origin") or None
        if source is None and headers.get("referer"):
            source = _origin_of(headers["referer"]) or "invalid"
        if source is not None and source.rstrip("/") not in self.allowed:
            await JSONResponse({"detail": "Origin not allowed"}, status_code=403)(scope, receive, send)
            return
        if headers.get(CSRF_HEADER) != "1":
            await JSONResponse({"detail": "Missing CSRF header"}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
