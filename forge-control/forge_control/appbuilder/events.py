"""Agent events (coordination contract §3.1), with bounded and redacted payloads.

Events say *what the agent did and decided*: stage started or finished, counts, files written, findings, and
limits reached. They never carry hidden reasoning, prompts, raw model output, raw provider errors, credentials or
file contents. Every string is redacted and truncated. ``data`` is reduced to bounded JSON-safe values, at most
``MAX_DATA_BYTES`` when JSON-encoded, including the ``status`` and ``at`` keys that every event carries.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from forge_control.intelligence.redaction import redact

STAGES = ("understand", "plan", "generate", "inspect", "review", "improve", "ready")
EventKind = Literal["stage_started", "stage_completed", "stage_skipped", "stage_failed", "message", "decision",
                    "file_written", "finding"]
EVENT_KINDS = ("stage_started", "stage_completed", "stage_skipped", "stage_failed", "message", "decision",
               "file_written", "finding")

#: User-facing run status for each stage (``event.data["status"]``). Terminal statuses are ``completed``,
#: ``failed``, ``cancelled`` and ``waiting_for_approval``.
STAGE_STATUS = {"understand": "understanding_requirements", "plan": "planning", "generate": "generating",
                "inspect": "reviewing", "review": "reviewing", "improve": "fixing", "ready": "completed"}
RUN_STATUSES = ("understanding_requirements", "planning", "generating", "reviewing", "fixing", "completed",
                "failed", "waiting_for_approval", "cancelled")

MAX_MESSAGE_CHARS = 500
MAX_STRING_CHARS = 300
MAX_LIST_ITEMS = 20
MAX_DICT_KEYS = 20
MAX_DEPTH = 3
MAX_DATA_BYTES = 4096
DEMO_PREFIX = "[DEMO] "


def safe_text(value: str, limit: int = MAX_STRING_CHARS) -> str:
    """Redact likely secrets, drop control characters (except newline and tab), then truncate."""
    cleaned = "".join(c for c in str(value) if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
    out = redact(cleaned).text
    return out if len(out) <= limit else out[: limit - 1] + "…"


def safe_data(value: Any, depth: int = 0) -> Any:
    """Reduce ``value`` to bounded, redacted, JSON-safe data. Unknown types become ``<TypeName>``."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return safe_text(value)
    if depth >= MAX_DEPTH:
        return "…"
    if isinstance(value, Mapping):
        return {safe_text(str(k), 64): safe_data(v, depth + 1) for k, v in list(value.items())[:MAX_DICT_KEYS]}
    if isinstance(value, list | tuple | set | frozenset):
        seq = list(value)
        out = [safe_data(v, depth + 1) for v in seq[:MAX_LIST_ITEMS]]
        if len(seq) > MAX_LIST_ITEMS:
            out.append(f"… {len(seq) - MAX_LIST_ITEMS} more")
        return out
    return f"<{type(value).__name__}>"


def _fit(data: dict[str, Any], status: str, at: str) -> dict[str, Any]:
    """Keep ``data`` under MAX_DATA_BYTES. Large keys are dropped (largest first) and the drop is recorded."""
    out = {**safe_data(data), "status": status, "at": at}
    if len(json.dumps(out)) <= MAX_DATA_BYTES:
        return out
    dropped = []
    for key in sorted((k for k in out if k not in ("status", "at")), key=lambda k: -len(json.dumps(out[k]))):
        dropped.append(key)
        del out[key]
        out["truncated"] = dropped[:10]
        if len(json.dumps(out)) <= MAX_DATA_BYTES:
            break
    return out


@dataclass(frozen=True)
class AgentEvent:
    stage: str
    kind: EventKind
    message: str
    data: dict[str, Any]
    simulated: bool

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError(f"Unknown stage: {self.stage!r}")
        if self.kind not in EVENT_KINDS:
            raise ValueError(f"Unknown event kind: {self.kind!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"stage": self.stage, "kind": self.kind, "message": self.message, "data": self.data,
                "simulated": self.simulated}


class EventLog:
    """Builds sanitised events and passes each one to ``on_event``. Callback exceptions propagate (§3.1): the
    API uses them to stop a build."""

    def __init__(self, on_event: Callable[[AgentEvent], None], *, simulated: bool,
                 now: Callable[[], datetime] | None = None) -> None:
        self.events: list[AgentEvent] = []
        self.simulated = simulated
        self._on_event = on_event
        self._now = now or (lambda: datetime.now(UTC))

    def emit(self, stage: str, kind: EventKind, message: str, *, status: str | None = None,
             **data: Any) -> AgentEvent:
        text = safe_text(message, MAX_MESSAGE_CHARS - len(DEMO_PREFIX))
        if self.simulated:
            text = DEMO_PREFIX + text
        at = self._now().astimezone(UTC).isoformat().replace("+00:00", "Z")
        event = AgentEvent(stage=stage, kind=kind, message=text,
                           data=_fit(data, status or STAGE_STATUS.get(stage, "failed"), at),
                           simulated=self.simulated)
        self.events.append(event)
        self._on_event(event)
        return event
