"""Task graph model (Phase 5): nodes, dependencies, declared outputs, retry policy and strict validation.

A ``TaskGraph`` is immutable and validated on construction: duplicate ids, unknown dependencies, self-dependencies,
cycles and graphs over the size caps are rejected with ``GraphValidationError`` before anything runs.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from forge_control.registry.base import validate_key

MAX_NODES = 64
MAX_DEPENDENCIES = 16
MAX_OUTPUTS = 32
MAX_INPUT_BYTES = 16_000
MAX_ATTEMPTS = 5
MAX_TIMEOUT_S = 900.0

#: Failure kinds a retry policy may retry (see ``diagnosis.FailureKind``). Dependency/validation/internal never retry.
RETRYABLE_KINDS = frozenset({"model", "timeout"})


class GraphValidationError(ValueError):
    """The graph (or a change to it) is invalid; nothing was run."""


@dataclass(frozen=True)
class RetryPolicy:
    #: Total attempts including the first (1 = no retry).
    max_attempts: int = 1
    #: Failure kinds that may be retried, and only when the diagnosis also says the failure is retryable.
    retry_on: frozenset[str] = RETRYABLE_KINDS
    #: Per-attempt wall-clock limit; the attempt is abandoned (never trusted) after it.
    timeout_s: float = 120.0

    def __post_init__(self) -> None:
        if not isinstance(self.max_attempts, int) or not 1 <= self.max_attempts <= MAX_ATTEMPTS:
            raise GraphValidationError(f"max_attempts must be between 1 and {MAX_ATTEMPTS}")
        object.__setattr__(self, "retry_on", frozenset(self.retry_on))
        if not self.retry_on <= RETRYABLE_KINDS:
            raise GraphValidationError(f"retry_on may only contain {sorted(RETRYABLE_KINDS)}")
        if not isinstance(self.timeout_s, (int, float)) or not 0 < self.timeout_s <= MAX_TIMEOUT_S:
            raise GraphValidationError(f"timeout_s must be in (0, {MAX_TIMEOUT_S}]")

    def to_json(self) -> dict[str, Any]:
        return {"max_attempts": self.max_attempts, "retry_on": sorted(self.retry_on), "timeout_s": float(self.timeout_s)}


@dataclass(frozen=True)
class TaskNode:
    """One unit of work for one specialist agent.

    ``inputs`` are static JSON params handed to the agent; ``outputs`` are the keys of ``StepResult.data`` the node
    must produce and the only keys passed along its outgoing edges (empty = nothing is passed on).
    """

    id: str
    agent: str
    depends_on: tuple[str, ...] = ()
    inputs: Mapping[str, Any] = field(default_factory=dict)
    outputs: tuple[str, ...] = ()
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    granted_permissions: frozenset[str] = frozenset()
    title: str = ""

    def __post_init__(self) -> None:
        try:
            validate_key(self.id)
            validate_key(self.agent)
        except ValueError as exc:
            raise GraphValidationError(str(exc)) from None
        deps = tuple(self.depends_on)
        if len(deps) > MAX_DEPENDENCIES:
            raise GraphValidationError(f"node '{self.id}' has more than {MAX_DEPENDENCIES} dependencies")
        if len(set(deps)) != len(deps):
            raise GraphValidationError(f"node '{self.id}' lists a dependency twice")
        if self.id in deps:
            raise GraphValidationError(f"node '{self.id}' depends on itself")
        outputs = tuple(self.outputs)
        if len(outputs) > MAX_OUTPUTS or len(set(outputs)) != len(outputs) or not all(
                isinstance(o, str) and 0 < len(o) <= 64 for o in outputs):
            raise GraphValidationError(f"node '{self.id}' has invalid outputs")
        if not isinstance(self.retry, RetryPolicy):
            raise GraphValidationError(f"node '{self.id}' retry must be a RetryPolicy")
        try:
            encoded = json.dumps(dict(self.inputs), sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            raise GraphValidationError(f"node '{self.id}' inputs are not JSON-serialisable") from None
        if len(encoded.encode()) > MAX_INPUT_BYTES:
            raise GraphValidationError(f"node '{self.id}' inputs exceed {MAX_INPUT_BYTES} bytes")
        object.__setattr__(self, "depends_on", deps)
        object.__setattr__(self, "outputs", outputs)
        # Private frozen copy: neither the caller nor an agent can change a validated graph.
        object.__setattr__(self, "inputs", MappingProxyType(json.loads(encoded)))
        object.__setattr__(self, "granted_permissions", frozenset(self.granted_permissions))

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "agent": self.agent, "depends_on": list(self.depends_on), "inputs": dict(self.inputs),
                "outputs": list(self.outputs), "retry": self.retry.to_json(),
                "granted_permissions": sorted(self.granted_permissions), "title": self.title}


@dataclass(frozen=True)
class TaskGraph:
    key: str
    nodes: tuple[TaskNode, ...]

    def __post_init__(self) -> None:
        try:
            validate_key(self.key)
        except ValueError as exc:
            raise GraphValidationError(str(exc)) from None
        nodes = tuple(self.nodes)
        if not nodes:
            raise GraphValidationError("a task graph needs at least one node")
        if len(nodes) > MAX_NODES:
            raise GraphValidationError(f"task graph has {len(nodes)} nodes; the limit is {MAX_NODES}")
        if not all(isinstance(n, TaskNode) for n in nodes):
            raise GraphValidationError("nodes must be TaskNode instances")
        ids = [n.id for n in nodes]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise GraphValidationError(f"duplicate node ids: {', '.join(dupes)}")
        known = set(ids)
        for n in nodes:
            missing = [d for d in n.depends_on if d not in known]
            if missing:
                raise GraphValidationError(f"node '{n.id}' depends on unknown node(s): {', '.join(missing)}")
        object.__setattr__(self, "nodes", nodes)
        cycle = _find_cycle(nodes)
        if cycle:
            raise GraphValidationError(f"dependency cycle: {' -> '.join(cycle)}")

    # --- queries -----------------------------------------------------------------------------------------------
    def node(self, node_id: str) -> TaskNode:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(n.id for n in self.nodes)

    def dependents(self, node_id: str) -> tuple[str, ...]:
        """Direct dependents, in declaration order."""
        return tuple(n.id for n in self.nodes if node_id in n.depends_on)

    def descendants(self, node_ids: Iterable[str]) -> tuple[str, ...]:
        """Every node transitively depending on any of ``node_ids`` (excluding them), in declaration order."""
        start = set(node_ids)
        found: set[str] = set()
        frontier = list(start)
        while frontier:
            current = frontier.pop()
            for dep in self.dependents(current):
                if dep not in found and dep not in start:
                    found.add(dep)
                    frontier.append(dep)
        return tuple(i for i in self.ids if i in found)

    def to_json(self) -> dict[str, Any]:
        return {"key": self.key, "nodes": [n.to_json() for n in self.nodes]}

    @property
    def digest(self) -> str:
        """Stable content hash: a checkpoint or repair proposal is bound to exactly this graph."""
        canonical = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def _find_cycle(nodes: tuple[TaskNode, ...]) -> list[str] | None:
    """Return one cycle as a path (first node repeated at the end), or None. Iterative DFS, deterministic."""
    deps = {n.id: n.depends_on for n in nodes}
    WHITE, GREY, BLACK = 0, 1, 2
    colour = dict.fromkeys(deps, WHITE)
    for root in deps:
        if colour[root] != WHITE:
            continue
        path: list[str] = [root]
        stack = [iter(deps[root])]
        colour[root] = GREY
        while stack:
            nxt = next(stack[-1], None)
            if nxt is None:
                colour[path.pop()] = BLACK
                stack.pop()
            elif colour[nxt] == GREY:
                return path[path.index(nxt):] + [nxt]
            elif colour[nxt] == WHITE:
                colour[nxt] = GREY
                path.append(nxt)
                stack.append(iter(deps[nxt]))
    return None


def graph_from_json(payload: Mapping[str, Any]) -> TaskGraph:
    """Build and validate a graph from its JSON form (``TaskGraph.to_json``). Raises ``GraphValidationError``."""
    if not isinstance(payload, Mapping) or set(payload) != {"key", "nodes"} or not isinstance(payload["nodes"], list):
        raise GraphValidationError("graph JSON must be {key, nodes[]}")
    if len(payload["nodes"]) > MAX_NODES:
        raise GraphValidationError(f"task graph has {len(payload['nodes'])} nodes; the limit is {MAX_NODES}")
    nodes = []
    allowed = {"id", "agent", "depends_on", "inputs", "outputs", "retry", "granted_permissions", "title"}
    for raw in payload["nodes"]:
        if not isinstance(raw, Mapping) or not set(raw) <= allowed or not {"id", "agent"} <= set(raw):
            raise GraphValidationError("graph node JSON has unexpected or missing fields")
        retry = raw.get("retry") or {}
        if not isinstance(retry, Mapping) or not set(retry) <= {"max_attempts", "retry_on", "timeout_s"}:
            raise GraphValidationError("retry policy JSON has unexpected fields")
        try:
            nodes.append(TaskNode(
                id=raw["id"], agent=raw["agent"], depends_on=tuple(raw.get("depends_on") or ()),
                inputs=dict(raw.get("inputs") or {}), outputs=tuple(raw.get("outputs") or ()),
                retry=RetryPolicy(**{**retry, **({"retry_on": frozenset(retry["retry_on"])} if "retry_on" in retry else {})}),
                granted_permissions=frozenset(raw.get("granted_permissions") or ()), title=str(raw.get("title") or "")))
        except TypeError as exc:
            raise GraphValidationError(f"invalid node JSON ({exc})") from None
    return TaskGraph(key=payload["key"], nodes=tuple(nodes))
