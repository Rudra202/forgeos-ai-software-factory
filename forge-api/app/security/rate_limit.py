"""In-memory sliding-window limiter for failed logins.

Keyed by client IP and by email, so neither spraying one account from many IPs nor many accounts
from one IP is unlimited. POC limitation: state is per-process and resets on restart; a shared
store (Redis/Postgres) is needed for multi-instance deployments.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

MAX_TRACKED_KEYS = 50_000


class LoginRateLimiter:
    """Keys starting with ``ip:`` use ``ip_max_failures`` (default: ``max_failures``); all others ``max_failures``.

    The per-IP limit is higher because clients behind one untrusted proxy share an IP bucket.
    """

    def __init__(self, max_failures: int, window_seconds: int, clock: Callable[[], float] = time.monotonic,
                 *, ip_max_failures: int | None = None) -> None:
        self.max_failures = max_failures
        self.ip_max_failures = ip_max_failures or max_failures
        self.window = window_seconds
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}

    def _limit(self, key: str) -> int:
        return self.ip_max_failures if key.startswith("ip:") else self.max_failures

    def _prune(self, key: str) -> deque[float]:
        q = self._failures.setdefault(key, deque())
        cutoff = self._clock() - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def retry_after(self, *keys: str) -> int | None:
        """Seconds until the caller may retry, or None if not limited."""
        waits = []
        for key in keys:
            q = self._prune(key)
            if len(q) >= self._limit(key):
                waits.append(int(q[0] + self.window - self._clock()) + 1)
        return max(waits) if waits else None

    def record_failure(self, *keys: str) -> None:
        now = self._clock()
        if len(self._failures) > MAX_TRACKED_KEYS:
            self._sweep()
        for key in keys:
            self._prune(key).append(now)

    def _sweep(self) -> None:
        """Drop keys with no failures inside the window, so distinct emails can't grow memory without bound."""
        for key in list(self._failures):
            if not self._prune(key):
                del self._failures[key]

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


class RequestRateLimiter:
    """Sliding-window limit on requests per key (e.g. GitHub-calling requests per user). Per process.

    ``hit`` records a request and returns None if allowed, or the seconds to wait if the key is over the
    limit (the refused request is not recorded).
    """

    def __init__(self, limit: int, window_seconds: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._inner = LoginRateLimiter(limit, window_seconds, clock)

    def hit(self, key: str) -> int | None:
        wait = self._inner.retry_after(key)
        if wait is None:
            self._inner.record_failure(key)
        return wait
