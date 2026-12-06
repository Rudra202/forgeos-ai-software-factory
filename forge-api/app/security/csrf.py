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
#: Most of a rejected request's body we read and discard before answering (see ``_reject``).
MAX_DRAIN_BYTES = 64 * 1024


def _origin_of(url: str) -> str | None:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


async def _drain_body(receive: Receive, limit: int = MAX_DRAIN_BYTES) -> bool:
    """Read and discard the request body. Returns False if it exceeded ``limit`` (reading stopped early)."""
    seen = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":  # http.disconnect: nothing left to read
            return True
        seen += len(message.get("body", b""))
        if not message.get("more_body", False):
            return True
        if seen > limit:
            return False


async def _reject(scope: Scope, receive: Receive, send: Send, detail: str) -> None:
    """Answer 403 once the client has finished sending (up to ``MAX_DRAIN_BYTES``).

    Replying while the client is still uploading invites a race where it sees a reset instead of the 403.
    Draining is bounded so a rejected client can't hold us reading. Past the bound we do NOT force
    ``Connection: close``: closing with unread bytes is what causes the reset (measured: 12/60 aborts at
    512 KiB with close, 0/60 without); the server discards the remainder itself to keep the connection.
    """
    await _drain_body(receive)
    await JSONResponse({"detail": detail}, status_code=403)(scope, receive, send)


class CSRFMiddleware:
    """``exempt_post_paths``: exact paths whose POSTs authenticate by other means and never use the session
    cookie (only the GitHub webhook, which is HMAC-signed). Nothing else is exempt."""

    def __init__(self, app: ASGIApp, allowed_origins: list[str], exempt_post_paths: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.allowed = {o.rstrip("/") for o in allowed_origins}
        self.exempt = exempt_post_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if scope["method"] == "POST" and scope["path"] in self.exempt:
            await self.app(scope, receive, send)
            return

        # ASGI header names are bytes; decode them, or every lookup below silently misses.
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        source = headers.get("origin") or None
        if source is None and headers.get("referer"):
            source = _origin_of(headers["referer"]) or "invalid"
        if source is not None and source.rstrip("/") not in self.allowed:
            await _reject(scope, receive, send, "Origin not allowed")
            return
        if headers.get(CSRF_HEADER) != "1":
            await _reject(scope, receive, send, "Missing CSRF header")
            return
        await self.app(scope, receive, send)
