"""In-memory sliding-window limiter for failed logins.

Keyed by client IP and by email, so neither spraying one account from many IPs nor many accounts
from one IP is unlimited. POC limitation: state is per-process and resets on restart; a shared
store (Redis/Postgres) is needed for multi-instance deployments.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable


class LoginRateLimiter:
    def __init__(self, max_failures: int, window_seconds: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}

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
            if len(q) >= self.max_failures:
                waits.append(int(q[0] + self.window - self._clock()) + 1)
        return max(waits) if waits else None

    def record_failure(self, *keys: str) -> None:
        now = self._clock()
        for key in keys:
            self._prune(key).append(now)

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)
