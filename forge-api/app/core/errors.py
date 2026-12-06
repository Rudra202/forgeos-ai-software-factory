"""Domain errors raised by services and mapped to HTTP responses in ``app.main``."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFound(DomainError):
    """Also used for resources the caller may not discover (never 403 for those)."""

    status_code = 404


class Forbidden(DomainError):
    """Caller can see the resource (is a member) but lacks the role for this action."""

    status_code = 403


class Conflict(DomainError):
    status_code = 409


class Unauthorized(DomainError):
    status_code = 401


class TooManyRequests(DomainError):
    status_code = 429

    def __init__(self, detail: str, retry_after: int) -> None:
        super().__init__(detail)
        self.retry_after = retry_after


class UpstreamUnavailable(DomainError):
    """An external service (GitHub) failed or is unreachable. The detail is generic."""

    status_code = 503
