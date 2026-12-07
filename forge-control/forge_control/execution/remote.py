"""Remote execution contract (Phase 4 foundations). **Nothing in this module executes code.**

A remote provider receives a validated source bundle and takes it through a fixed lifecycle::

    upload(bundle) -> build -> start_preview -> status/logs (poll) -> stop -> cleanup

Every state change goes through ``TRANSITIONS``; anything else raises ``IllegalTransition``. The contract pins down the
safety properties a real provider (a remote container/VM service, added later) must keep:

* **Bundles**: relative, canonical POSIX paths only (no traversal, drive letters, backslashes, ``.``/empty parts or
  case-insensitive duplicates); caps on file count, per-file and total size; a deterministic sha256 content hash.
* **Limits** (``RemoteLimits``): CPU, memory, disk and a wall-clock timeout covering the whole session.
* **Network** (``NetworkPolicy``): denied by default; the only possible exceptions are https package registries
  from ``KNOWN_REGISTRIES``.
* **Logs** (``BoundedLog``): secrets redacted, lines truncated, oldest lines dropped beyond a line/byte budget.
* **Preview URLs** (``PreviewSigner``): short-lived, HMAC-signed and bound to the owner and session.
* **Cleanup** is idempotent: it works from any state, and again after it has already run.

Providers here:

* ``DisabledRemoteProvider`` (default) refuses every operation with ``RemoteUnavailable``.
* ``FakeRemoteProvider`` is deterministic and in-memory for tests and demos, with scriptable failures
  (``build_fail``, ``timeout``, ``provider_down``, ``oom``). It never runs anything: ``executed_code`` is always False.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import quote, urlsplit

from forge_control.execution.base import _validate_relative_path
from forge_control.execution.sandbox import CancelToken
from forge_control.intelligence.redaction import redact

# ---------------------------------------------------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------------------------------------------------


class RemoteError(Exception):
    """Base class. ``str(exc)`` is safe to show to users (no secrets, no file contents)."""


class InvalidBundle(RemoteError, ValueError):
    """The bundle breaks a path, size or count rule."""


class PolicyViolation(RemoteError, ValueError):
    """A limit or network policy is outside what the contract allows."""


class IllegalTransition(RemoteError):
    def __init__(self, session_id: str, current: RemoteState, target: RemoteState) -> None:
        super().__init__(f"Session {session_id}: cannot go from '{current}' to '{target}'")
        self.current = current
        self.target = target


class UnknownSession(RemoteError, KeyError):
    def __str__(self) -> str:  # KeyError would repr() the message
        return str(self.args[0]) if self.args else "Unknown session"


class RemoteUnavailable(RemoteError):
    """The provider is disabled or cannot be reached. ``retryable`` says whether a later attempt may succeed."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class PreviewDenied(RemoteError):
    """A preview token is invalid, expired, or belongs to another owner/session."""


# ---------------------------------------------------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------------------------------------------------


class RemoteState(StrEnum):
    CREATED = "created"
    UPLOADED = "uploaded"
    BUILDING = "building"
    BUILT = "built"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    CLEANED = "cleaned"


S = RemoteState
#: The only allowed state changes. ``cleanup`` from an active state first cancels (active -> CANCELLED -> CLEANED).
TRANSITIONS: Mapping[RemoteState, frozenset[RemoteState]] = {
    S.CREATED: frozenset({S.UPLOADED, S.FAILED, S.CANCELLED}),
    S.UPLOADED: frozenset({S.BUILDING, S.CANCELLED, S.TIMED_OUT}),
    S.BUILDING: frozenset({S.BUILT, S.FAILED, S.TIMED_OUT, S.CANCELLED}),
    S.BUILT: frozenset({S.STARTING, S.CANCELLED, S.TIMED_OUT}),
    S.STARTING: frozenset({S.RUNNING, S.FAILED, S.TIMED_OUT, S.CANCELLED}),
    S.RUNNING: frozenset({S.STOPPING, S.FAILED, S.TIMED_OUT, S.CANCELLED}),
    S.STOPPING: frozenset({S.STOPPED, S.FAILED}),
    S.STOPPED: frozenset({S.CLEANED}),
    S.FAILED: frozenset({S.CLEANED}),
    S.TIMED_OUT: frozenset({S.CLEANED}),
    S.CANCELLED: frozenset({S.CLEANED}),
    S.CLEANED: frozenset(),
}
#: Finished, waiting only for cleanup.
FINISHED = frozenset({S.STOPPED, S.FAILED, S.TIMED_OUT, S.CANCELLED})
#: States from which ``cancel`` / wall-clock timeout apply.
ACTIVE = frozenset({S.UPLOADED, S.BUILDING, S.BUILT, S.STARTING, S.RUNNING})

FailureKind = Literal["build_failed", "timeout", "provider_down", "oom", "cancelled", "start_failed"]


def check_transition(session_id: str, current: RemoteState, target: RemoteState) -> None:
    if target not in TRANSITIONS[current]:
        raise IllegalTransition(session_id, current, target)


# ---------------------------------------------------------------------------------------------------------------------
# Bundle
# ---------------------------------------------------------------------------------------------------------------------

MAX_BUNDLE_FILES = 2_000
MAX_BUNDLE_FILE_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_BYTES = 25 * 1024 * 1024
MAX_PATH_CHARS = 240


def _canonical_path(path: str) -> str:
    _validate_relative_path(path)  # no NUL, backslash, ':' (drives/ADS), absolute or '..'
    if len(path) > MAX_PATH_CHARS:
        raise ValueError(f"Path too long: {path[:40]}...")
    raw_parts = path.split("/")
    if any(part in ("", ".") for part in raw_parts) or any(ord(c) < 32 for c in path):
        raise ValueError(f"Path must be canonical (no empty or '.' segments, no control characters): {path!r}")
    return str(PurePosixPath(path))


@dataclass(frozen=True)
class Bundle:
    """Validated, immutable source bundle. Text values are stored UTF-8 encoded."""

    files: Mapping[str, bytes]
    total_bytes: int
    #: sha256 over the sorted (path, size, content) entries; identical inputs give identical hashes.
    content_hash: str

    @classmethod
    def from_files(cls, files: Mapping[str, str | bytes], *, max_files: int = MAX_BUNDLE_FILES,
                   max_file_bytes: int = MAX_BUNDLE_FILE_BYTES, max_total_bytes: int = MAX_BUNDLE_BYTES) -> Bundle:
        if not files:
            raise InvalidBundle("Bundle is empty")
        if len(files) > max_files:
            raise InvalidBundle(f"Too many files ({len(files)}; max {max_files})")
        out: dict[str, bytes] = {}
        folded: dict[str, str] = {}
        total = 0
        for raw_path, content in files.items():
            try:
                path = _canonical_path(raw_path)
            except ValueError as exc:
                raise InvalidBundle(str(exc)) from None
            key = path.casefold()
            if key in folded:
                raise InvalidBundle(f"Duplicate path (case-insensitive): {path!r} and {folded[key]!r}")
            folded[key] = path
            data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            if len(data) > max_file_bytes:
                raise InvalidBundle(f"File too large: {path} ({len(data)} bytes; max {max_file_bytes})")
            total += len(data)
            if total > max_total_bytes:
                raise InvalidBundle(f"Bundle too large (over {max_total_bytes} bytes)")
            out[path] = data
        digest = hashlib.sha256()
        for path in sorted(out):
            digest.update(path.encode("utf-8") + b"\0" + str(len(out[path])).encode() + b"\0" + out[path])
        return cls(files=dict(out), total_bytes=total, content_hash="sha256:" + digest.hexdigest())


# ---------------------------------------------------------------------------------------------------------------------
# Limits and network policy
# ---------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RemoteLimits:
    cpus: float = 1.0
    memory_mb: int = 1024
    disk_mb: int = 2048
    #: Wall-clock budget for the whole session (upload to stop), in seconds.
    wall_clock_s: int = 900

    def __post_init__(self) -> None:
        if not 0.25 <= self.cpus <= 4:
            raise PolicyViolation("cpus must be between 0.25 and 4")
        if not 128 <= self.memory_mb <= 8192:
            raise PolicyViolation("memory_mb must be between 128 and 8192")
        if not 64 <= self.disk_mb <= 20_480:
            raise PolicyViolation("disk_mb must be between 64 and 20480")
        if not 1 <= self.wall_clock_s <= 3600:
            raise PolicyViolation("wall_clock_s must be between 1 and 3600")


#: Package registries a policy may allow (https only). Anything else stays blocked.
KNOWN_REGISTRIES = frozenset({"registry.npmjs.org", "registry.yarnpkg.com", "pypi.org", "files.pythonhosted.org"})
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


@dataclass(frozen=True)
class NetworkPolicy:
    """Egress policy: deny everything unless a known package registry is explicitly allowed."""

    allowed_registries: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        hosts = frozenset(h.strip().lower() for h in self.allowed_registries)
        for host in hosts:
            if not _HOST.match(host) or host not in KNOWN_REGISTRIES:
                raise PolicyViolation(f"'{host}' is not an allowed package registry")
        object.__setattr__(self, "allowed_registries", hosts)

    @property
    def deny_all(self) -> bool:
        return not self.allowed_registries

    def allows(self, url: str) -> bool:
        """True only for ``https://<allowed registry>[:443]/...`` without credentials."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return False
        if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
            return False
        return (parts.hostname or "") in self.allowed_registries


# ---------------------------------------------------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------------------------------------------------

MAX_LOG_LINES = 2_000
MAX_LOG_BYTES = 256 * 1024
MAX_LOG_LINE_CHARS = 2_000


@dataclass(frozen=True)
class LogChunk:
    lines: tuple[str, ...]
    #: Pass as ``since`` to get only newer lines.
    next_offset: int
    #: Lines dropped from the front because of the budget (never returned again).
    dropped: int


class BoundedLog:
    """Append-only log with redaction and a line/byte budget (oldest lines are dropped first)."""

    def __init__(self, *, max_lines: int = MAX_LOG_LINES, max_bytes: int = MAX_LOG_BYTES,
                 secrets: Iterable[str] = ()) -> None:
        self._lines: deque[str] = deque()
        self._bytes = 0
        self._first = 0  # absolute offset of self._lines[0]
        self._max_lines = max_lines
        self._max_bytes = max_bytes
        self._secrets = tuple(s for s in secrets if s and len(s) >= 6)
        self._lock = threading.Lock()

    def append(self, text: str) -> None:
        for raw in str(text).splitlines() or [""]:
            line = redact(raw).text
            for secret in self._secrets:
                line = line.replace(secret, "[REDACTED]")
            if len(line) > MAX_LOG_LINE_CHARS:
                line = line[:MAX_LOG_LINE_CHARS] + " …[truncated]"
            size = len(line.encode("utf-8")) + 1
            with self._lock:
                self._lines.append(line)
                self._bytes += size
                while self._lines and (len(self._lines) > self._max_lines or self._bytes > self._max_bytes):
                    self._bytes -= len(self._lines.popleft().encode("utf-8")) + 1
                    self._first += 1

    def read(self, since: int = 0) -> LogChunk:
        with self._lock:
            end = self._first + len(self._lines)
            start = max(since, self._first)
            lines = tuple(list(self._lines)[start - self._first:]) if start < end else ()
            return LogChunk(lines=lines, next_offset=end, dropped=self._first)


# ---------------------------------------------------------------------------------------------------------------------
# Preview URLs
# ---------------------------------------------------------------------------------------------------------------------

MIN_PREVIEW_TTL_S = 30
MAX_PREVIEW_TTL_S = 3_600


@dataclass(frozen=True)
class PreviewGrant:
    url: str
    token: str
    session_id: str
    owner_id: str
    expires_at: float

    def __repr__(self) -> str:  # the token is a bearer credential
        return f"PreviewGrant(session_id={self.session_id!r}, owner_id={self.owner_id!r}, expires_at={self.expires_at})"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class PreviewSigner:
    """Issues and verifies short-lived preview tokens: HMAC-SHA256 over (session, owner, expiry)."""

    def __init__(self, secret: bytes, *, base_url: str = "https://preview.invalid",
                 clock: Callable[[], float] = time.time) -> None:
        if len(secret) < 32:
            raise ValueError("Preview signing secret must be at least 32 bytes")
        if not base_url.startswith("https://"):
            raise ValueError("Preview base URL must be https")
        self._secret = secret
        self._base = base_url.rstrip("/")
        self._clock = clock

    def __repr__(self) -> str:
        return f"PreviewSigner(base_url={self._base!r})"

    def issue(self, session_id: str, owner_id: str, ttl_s: int, *, not_after: float | None = None) -> PreviewGrant:
        if not MIN_PREVIEW_TTL_S <= ttl_s <= MAX_PREVIEW_TTL_S:
            raise PolicyViolation(f"Preview TTL must be between {MIN_PREVIEW_TTL_S} and {MAX_PREVIEW_TTL_S} seconds")
        if not session_id or not owner_id:
            raise ValueError("session_id and owner_id are required")
        expires = int(self._clock() + ttl_s)
        if not_after is not None:
            expires = min(expires, int(not_after))
        payload = _b64(json.dumps({"s": session_id, "o": owner_id, "e": expires}, separators=(",", ":")).encode())
        token = f"{payload}.{self._sign(payload)}"
        url = f"{self._base}/p/{quote(session_id, safe='')}?t={quote(token, safe='')}"
        return PreviewGrant(url=url, token=token, session_id=session_id, owner_id=owner_id, expires_at=float(expires))

    def verify(self, token: str, *, owner_id: str, session_id: str) -> None:
        """Raise ``PreviewDenied`` unless the token is authentic, unexpired and bound to this owner and session."""
        try:
            payload, signature = token.split(".", 1)
            if not hmac.compare_digest(signature, self._sign(payload)):
                raise PreviewDenied("Invalid preview token")
            claims = json.loads(_unb64(payload))
            s, o, e = claims["s"], claims["o"], int(claims["e"])
        except PreviewDenied:
            raise
        except (ValueError, KeyError, TypeError, AttributeError):
            raise PreviewDenied("Invalid preview token") from None
        if s != session_id or o != owner_id:
            raise PreviewDenied("Preview token belongs to another session or owner")
        if self._clock() >= e:
            raise PreviewDenied("Preview link has expired")

    def _sign(self, payload: str) -> str:
        return _b64(hmac.new(self._secret, payload.encode(), hashlib.sha256).digest())


# ---------------------------------------------------------------------------------------------------------------------
# Provider contract
# ---------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RemoteCapabilities:
    provider: str
    #: True only when a reviewed isolation mechanism enforces every boundary (never for the fake/disabled ones).
    validated: bool
    #: True when this provider would actually run code (False for fake/disabled).
    executes_code: bool
    reason: str = ""


@dataclass(frozen=True)
class RemoteStatus:
    session_id: str
    owner_id: str
    state: RemoteState
    failure: FailureKind | None = None
    message: str = ""
    content_hash: str = ""
    #: Truthful flag for the UI: did any code actually run?
    executed_code: bool = False
    preview_expires_at: float | None = None


class RemoteExecutionProvider(ABC):
    """Lifecycle: ``upload`` → ``build`` → ``start_preview`` → ``status``/``logs`` → ``stop`` → ``cleanup``.

    Implementations must: enforce ``TRANSITIONS`` (``IllegalTransition``), raise ``UnknownSession`` for unknown ids
    (except ``cleanup``, which is a no-op), honour ``CancelToken`` and the wall-clock limit, keep logs bounded and
    redacted, and make ``cleanup`` idempotent from any state.
    """

    name: str

    @abstractmethod
    def capabilities(self) -> RemoteCapabilities: ...

    @abstractmethod
    def upload(self, bundle: Bundle, *, owner_id: str, limits: RemoteLimits | None = None,
               network: NetworkPolicy | None = None) -> RemoteStatus: ...

    @abstractmethod
    def build(self, session_id: str, cancel: CancelToken | None = None) -> RemoteStatus: ...

    @abstractmethod
    def start_preview(self, session_id: str, *, ttl_s: int = 600) -> PreviewGrant: ...

    @abstractmethod
    def status(self, session_id: str) -> RemoteStatus: ...

    @abstractmethod
    def logs(self, session_id: str, *, since: int = 0) -> LogChunk: ...

    @abstractmethod
    def cancel(self, session_id: str) -> RemoteStatus: ...

    @abstractmethod
    def stop(self, session_id: str) -> RemoteStatus: ...

    @abstractmethod
    def cleanup(self, session_id: str) -> None: ...


class DisabledRemoteProvider(RemoteExecutionProvider):
    """Default: remote execution is not configured. Every operation is refused; nothing is uploaded."""

    name = "disabled"
    _MSG = "Remote execution is disabled on this server."

    def capabilities(self) -> RemoteCapabilities:
        return RemoteCapabilities(self.name, validated=False, executes_code=False, reason=self._MSG)

    def upload(self, bundle: Bundle, *, owner_id: str, limits: RemoteLimits | None = None,
               network: NetworkPolicy | None = None) -> RemoteStatus:
        raise RemoteUnavailable(self._MSG)

    def build(self, session_id: str, cancel: CancelToken | None = None) -> RemoteStatus:
        raise RemoteUnavailable(self._MSG)

    def start_preview(self, session_id: str, *, ttl_s: int = 600) -> PreviewGrant:
        raise RemoteUnavailable(self._MSG)

    def status(self, session_id: str) -> RemoteStatus:
        raise UnknownSession(f"Unknown session: {session_id}")

    def logs(self, session_id: str, *, since: int = 0) -> LogChunk:
        raise UnknownSession(f"Unknown session: {session_id}")

    def cancel(self, session_id: str) -> RemoteStatus:
        raise UnknownSession(f"Unknown session: {session_id}")

    def stop(self, session_id: str) -> RemoteStatus:
        raise UnknownSession(f"Unknown session: {session_id}")

    def cleanup(self, session_id: str) -> None:
        return None


# ---------------------------------------------------------------------------------------------------------------------
# Fake provider
# ---------------------------------------------------------------------------------------------------------------------

Scripted = Literal["build_fail", "timeout", "provider_down", "oom"]
_OPS = ("upload", "build", "start_preview", "running")


@dataclass
class _Session:
    session_id: str
    owner_id: str
    bundle: Bundle
    limits: RemoteLimits
    network: NetworkPolicy
    started_at: float
    log: BoundedLog
    state: RemoteState = RemoteState.CREATED
    failure: FailureKind | None = None
    message: str = ""
    preview_expires_at: float | None = None
    history: list[RemoteState] = field(default_factory=list)


class FakeRemoteProvider(RemoteExecutionProvider):
    """Deterministic in-memory provider. **Simulated**: it never runs code (``executed_code`` is always False).

    ``script`` maps an operation (``upload``, ``build``, ``start_preview``, ``running``) to a scripted failure:

    * ``provider_down``: the call raises ``RemoteUnavailable(retryable=True)``; the session state does not change.
    * ``build_fail`` (build): FAILED / ``build_failed`` with a build log.
    * ``timeout``: the operation exceeds the wall-clock limit -> TIMED_OUT.
    * ``oom``: FAILED / ``oom`` (during build or start_preview; under ``running`` on the first status poll).

    ``build_s``/``start_s`` are simulated durations added to the injectable ``clock`` (no real sleeping).
    """

    name = "fake"

    def __init__(self, *, script: Mapping[str, Scripted] | None = None, clock: Callable[[], float] | None = None,
                 signer: PreviewSigner | None = None, build_s: float = 5.0, start_s: float = 1.0,
                 secrets: Iterable[str] = ()) -> None:
        for op, failure in (script or {}).items():
            if op not in _OPS or failure not in ("build_fail", "timeout", "provider_down", "oom"):
                raise ValueError(f"Invalid script entry: {op!r} -> {failure!r}")
        self._script = dict(script or {})
        self._now = [0.0]
        self._clock = clock or (lambda: self._now[0])
        self._signer = signer or PreviewSigner(b"fake-remote-provider-signing-key-0123456789", clock=self._clock)
        self._build_s = build_s
        self._start_s = start_s
        self._secrets = tuple(secrets)
        self._sessions: dict[str, _Session] = {}
        self._seq = 0
        self._lock = threading.RLock()
        self.cleanups: list[str] = []

    # ---- test helpers ----------------------------------------------------------------------------------------------
    def advance(self, seconds: float) -> None:
        """Move the built-in clock forward (only when no external clock was injected)."""
        self._now[0] += seconds

    def verify_preview(self, token: str, *, owner_id: str, session_id: str) -> None:
        self._signer.verify(token, owner_id=owner_id, session_id=session_id)

    # ---- contract ----------------------------------------------------------------------------------------------------
    def capabilities(self) -> RemoteCapabilities:
        return RemoteCapabilities(self.name, validated=False, executes_code=False,
                                  reason="Simulated provider for tests and demos; no code is executed.")

    def upload(self, bundle: Bundle, *, owner_id: str, limits: RemoteLimits | None = None,
               network: NetworkPolicy | None = None) -> RemoteStatus:
        if not isinstance(bundle, Bundle):
            raise InvalidBundle("upload() needs a validated Bundle (use Bundle.from_files)")
        if not owner_id:
            raise ValueError("owner_id is required")
        self._maybe_down("upload")
        with self._lock:
            self._seq += 1
            sid = f"fake-{self._seq:06d}"
            session = _Session(sid, owner_id, bundle, limits or RemoteLimits(), network or NetworkPolicy(),
                               self._clock(), BoundedLog(secrets=self._secrets))
            self._sessions[sid] = session
            session.history.append(session.state)
            session.log.append(f"upload: {len(bundle.files)} files, {bundle.total_bytes} bytes, {bundle.content_hash}")
            egress = "denied" if session.network.deny_all else "registries: " + ", ".join(
                sorted(session.network.allowed_registries))
            session.log.append(f"network egress {egress}")
            self._move(session, S.UPLOADED)
            return self._status(session)

    def build(self, session_id: str, cancel: CancelToken | None = None) -> RemoteStatus:
        with self._lock:
            session = self._get(session_id)
            self._expire(session)
            check_transition(session_id, session.state, S.BUILDING)
            self._maybe_down("build")
            self._move(session, S.BUILDING)
            session.log.append("build: started (simulated)")
            if cancel is not None and cancel.cancelled:
                return self._cancel(session, "Build cancelled")
            scripted = self._script.get("build")
            self._tick(self._build_s)
            if scripted == "timeout" or self._over_budget(session):
                return self._time_out(session)
            if cancel is not None and cancel.cancelled:
                return self._cancel(session, "Build cancelled")
            if scripted == "build_fail":
                session.log.append("build: error: compilation failed (simulated)")
                return self._fail(session, "build_failed", "Build failed")
            if scripted == "oom":
                session.log.append("build: killed: out of memory (simulated)")
                return self._fail(session, "oom", f"Out of memory (limit {session.limits.memory_mb} MB)")
            session.log.append("build: succeeded (simulated)")
            self._move(session, S.BUILT)
            return self._status(session)

    def start_preview(self, session_id: str, *, ttl_s: int = 600) -> PreviewGrant:
        if not MIN_PREVIEW_TTL_S <= ttl_s <= MAX_PREVIEW_TTL_S:
            raise PolicyViolation(f"Preview TTL must be between {MIN_PREVIEW_TTL_S} and {MAX_PREVIEW_TTL_S} seconds")
        with self._lock:
            session = self._get(session_id)
            self._expire(session)
            check_transition(session_id, session.state, S.STARTING)
            self._maybe_down("start_preview")
            self._move(session, S.STARTING)
            scripted = self._script.get("start_preview")
            self._tick(self._start_s)
            if scripted == "timeout" or self._over_budget(session):
                self._time_out(session)
                raise RemoteUnavailable("Preview did not start within the time limit")
            if scripted == "oom":
                self._fail(session, "oom", f"Out of memory (limit {session.limits.memory_mb} MB)")
                raise RemoteUnavailable("Preview ran out of memory")
            self._move(session, S.RUNNING)
            deadline = session.started_at + session.limits.wall_clock_s
            grant = self._signer.issue(session.session_id, session.owner_id, ttl_s, not_after=deadline)
            session.preview_expires_at = grant.expires_at
            session.log.append("preview: running (simulated)")
            return grant

    def status(self, session_id: str) -> RemoteStatus:
        with self._lock:
            session = self._get(session_id)
            self._expire(session)
            if session.state is S.RUNNING and self._script.get("running") == "oom":
                session.log.append("preview: killed: out of memory (simulated)")
                self._fail(session, "oom", f"Out of memory (limit {session.limits.memory_mb} MB)")
            return self._status(session)

    def logs(self, session_id: str, *, since: int = 0) -> LogChunk:
        with self._lock:
            return self._get(session_id).log.read(since)

    def cancel(self, session_id: str) -> RemoteStatus:
        with self._lock:
            session = self._get(session_id)
            if session.state in ACTIVE:
                self._cancel(session, "Cancelled by request")
            elif session.state not in FINISHED:
                check_transition(session_id, session.state, S.CANCELLED)
            return self._status(session)

    def stop(self, session_id: str) -> RemoteStatus:
        with self._lock:
            session = self._get(session_id)
            self._expire(session)
            check_transition(session_id, session.state, S.STOPPING)
            self._move(session, S.STOPPING)
            session.preview_expires_at = None
            session.log.append("preview: stopped")
            self._move(session, S.STOPPED)
            return self._status(session)

    def cleanup(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.state is S.CLEANED:
                return  # idempotent
            if session.state in ACTIVE or session.state is S.CREATED:
                self._cancel(session, "Cancelled by cleanup")
            elif session.state is S.STOPPING:
                self._move(session, S.STOPPED)
            session.preview_expires_at = None
            session.log.append("cleanup: resources released")
            self._move(session, S.CLEANED)
            session.bundle = Bundle(files={}, total_bytes=0, content_hash=session.bundle.content_hash)
            self.cleanups.append(session_id)

    # ---- internals ---------------------------------------------------------------------------------------------------
    def _get(self, session_id: str) -> _Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise UnknownSession(f"Unknown session: {session_id}")
        return session

    def _maybe_down(self, op: str) -> None:
        if self._script.get(op) == "provider_down":
            raise RemoteUnavailable("Remote execution provider is unreachable (simulated)", retryable=True)

    def _tick(self, seconds: float) -> None:
        self._now[0] += seconds  # simulated duration; an external clock is the caller's to advance

    def _over_budget(self, session: _Session) -> bool:
        return self._clock() - session.started_at > session.limits.wall_clock_s

    def _expire(self, session: _Session) -> None:
        if session.state in ACTIVE and self._over_budget(session):
            self._time_out(session)

    def _move(self, session: _Session, target: RemoteState) -> None:
        check_transition(session.session_id, session.state, target)
        session.state = target
        session.history.append(target)

    def _fail(self, session: _Session, kind: FailureKind, message: str) -> RemoteStatus:
        session.failure, session.message, session.preview_expires_at = kind, message, None
        self._move(session, S.FAILED)
        return self._status(session)

    def _time_out(self, session: _Session) -> RemoteStatus:
        session.failure, session.preview_expires_at = "timeout", None
        session.message = f"Wall-clock limit of {session.limits.wall_clock_s}s exceeded"
        session.log.append(f"timeout: {session.message}")
        self._move(session, S.TIMED_OUT)
        return self._status(session)

    def _cancel(self, session: _Session, message: str) -> RemoteStatus:
        session.failure, session.message, session.preview_expires_at = "cancelled", message, None
        session.log.append(f"cancel: {message}")
        self._move(session, S.CANCELLED)
        return self._status(session)

    def _status(self, session: _Session) -> RemoteStatus:
        return RemoteStatus(session.session_id, session.owner_id, session.state, session.failure, session.message,
                            session.bundle.content_hash, executed_code=False,
                            preview_expires_at=session.preview_expires_at)
