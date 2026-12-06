"""Correlation IDs: every request gets an ``X-Request-ID`` (a safe client value is kept, anything else replaced).

The ID is returned in the response header, attached to every log record as ``request_id`` (``-`` outside a
request), and included in generic 500 responses as ``reference`` so a user can quote it without seeing internals.
Job workers log their job IDs instead. Nothing secret is ever put in the ID.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_SAFE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
current_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("forgeos_request_id", default="-")
_installed = False
log = logging.getLogger("forgeos")


def install_log_record_factory() -> None:
    """Attach ``request_id`` to every log record (idempotent)."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):  # noqa: ANN002, ANN003
        record = previous(*args, **kwargs)
        record.request_id = current_request_id.get()
        return record

    logging.setLogRecordFactory(factory)
    _installed = True


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"x-request-id"), "")
        request_id = incoming if _SAFE.match(incoming) else uuid.uuid4().hex
        token = current_request_id.set(request_id)

        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            # Handled here, while the ID is still bound: the log entry and the generic body carry the same reference.
            # No exception text, paths or configuration reach the client.
            log.exception("Unhandled error (request %s)", request_id)
            if started:
                raise
            body = json.dumps({"detail": "Internal server error", "reference": request_id}).encode()
            await send({"type": "http.response.start", "status": 500,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                    (b"x-request-id", request_id.encode())]})
            await send({"type": "http.response.body", "body": body})
        finally:
            current_request_id.reset(token)
