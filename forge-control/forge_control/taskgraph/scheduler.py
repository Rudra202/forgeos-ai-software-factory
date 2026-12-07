"""Deterministic, dependency-aware scheduling (pure functions over a graph and node statuses).

Ordering is fully determined by the graph: Kahn's algorithm with ties broken by declaration order. The runner takes
batches of at most ``limit`` ready nodes, so the same graph and outcomes always produce the same execution order.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from forge_control.taskgraph.model import TaskGraph

MAX_CONCURRENCY = 8


class NodeStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    #: A dependency failed or is blocked; runs again once its dependencies succeed (e.g. after resume).
    BLOCKED = "blocked"
    #: Not started because the run stopped (fail-fast); runs again on resume.
    SKIPPED = "skipped"


#: Statuses that a resume re-runs.
UNFINISHED = frozenset({NodeStatus.PENDING, NodeStatus.FAILED, NodeStatus.BLOCKED, NodeStatus.SKIPPED})


def validate_concurrency(limit: int) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_CONCURRENCY:
        raise ValueError(f"concurrency limit must be between 1 and {MAX_CONCURRENCY}")
    return limit


def topological_order(graph: TaskGraph) -> tuple[str, ...]:
    """Kahn's algorithm; among nodes whose dependencies are done, the earliest declared goes first."""
    index = {nid: i for i, nid in enumerate(graph.ids)}
    remaining = {n.id: set(n.depends_on) for n in graph.nodes}
    order: list[str] = []
    while remaining:
        ready = sorted((nid for nid, deps in remaining.items() if not deps), key=index.__getitem__)
        if not ready:  # unreachable for a validated graph
            raise ValueError("graph has a cycle")
        nid = ready[0]
        order.append(nid)
        del remaining[nid]
        for deps in remaining.values():
            deps.discard(nid)
    return tuple(order)


def ready_nodes(graph: TaskGraph, statuses: Mapping[str, NodeStatus]) -> tuple[str, ...]:
    """Pending nodes whose dependencies all succeeded, in topological order."""
    return tuple(nid for nid in topological_order(graph)
                 if statuses[nid] is NodeStatus.PENDING
                 and all(statuses[d] is NodeStatus.SUCCEEDED for d in graph.node(nid).depends_on))


def next_batch(graph: TaskGraph, statuses: Mapping[str, NodeStatus], limit: int) -> tuple[str, ...]:
    return ready_nodes(graph, statuses)[:validate_concurrency(limit)]


def block_dependents(graph: TaskGraph, statuses: dict[str, NodeStatus], failed: str) -> tuple[str, ...]:
    """Mark every not-yet-finished transitive dependent of ``failed`` BLOCKED; return them (declaration order)."""
    blocked = tuple(nid for nid in graph.descendants([failed])
                    if statuses[nid] in (NodeStatus.PENDING, NodeStatus.SKIPPED))
    for nid in blocked:
        statuses[nid] = NodeStatus.BLOCKED
    return blocked


def is_settled(graph: TaskGraph, statuses: Mapping[str, NodeStatus]) -> bool:
    """True when nothing more can run without outside action (resume / repair)."""
    return not ready_nodes(graph, statuses)
