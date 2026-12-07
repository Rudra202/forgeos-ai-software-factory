"""Graph run state and its JSON checkpoint (reusing ``forge_control.checkpoint`` for node results).

A checkpoint is bound to one graph by its digest and validated strictly on load, in the spirit of forge-api's
``_validate_resume``: every node of the graph must be present exactly once, each record must be internally consistent
(e.g. a succeeded node has a succeeded result, its declared outputs and only succeeded dependencies) and nothing
else is accepted. A tampered, stale or malformed checkpoint raises ``CheckpointError``; it is never "repaired".
Resuming re-runs only nodes that did not succeed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from forge_control.checkpoint import deserialize_result, serialize_result
from forge_control.contracts import StepResult, StepStatus
from forge_control.taskgraph.diagnosis import Diagnosis
from forge_control.taskgraph.model import MAX_ATTEMPTS, TaskGraph
from forge_control.taskgraph.scheduler import NodeStatus

GRAPH_CHECKPOINT_VERSION = 1
MAX_CHECKPOINT_BYTES = 4_000_000
_TOP_KEYS = {"v", "graph", "digest", "nodes"}
_NODE_KEYS = {"status", "attempts", "result", "diagnosis"}


class CheckpointError(ValueError):
    """The checkpoint does not describe a consistent state of this graph."""


@dataclass
class NodeRecord:
    status: NodeStatus = NodeStatus.PENDING
    attempts: int = 0
    result: StepResult | None = None
    diagnosis: Diagnosis | None = None


@dataclass
class GraphState:
    graph_key: str
    digest: str
    nodes: dict[str, NodeRecord] = field(default_factory=dict)

    @classmethod
    def fresh(cls, graph: TaskGraph) -> GraphState:
        return cls(graph.key, graph.digest, {nid: NodeRecord() for nid in graph.ids})

    @property
    def statuses(self) -> dict[str, NodeStatus]:
        return {nid: rec.status for nid, rec in self.nodes.items()}

    def ids_with(self, *statuses: NodeStatus) -> tuple[str, ...]:
        return tuple(nid for nid, rec in self.nodes.items() if rec.status in statuses)

    @property
    def completed(self) -> bool:
        return all(rec.status is NodeStatus.SUCCEEDED for rec in self.nodes.values())

    def for_resume(self) -> GraphState:
        """Keep succeeded nodes; every other node goes back to PENDING with a clean record."""
        return GraphState(self.graph_key, self.digest, {
            nid: (replace(rec) if rec.status is NodeStatus.SUCCEEDED else NodeRecord())
            for nid, rec in self.nodes.items()})

    # --- JSON ----------------------------------------------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        return {"v": GRAPH_CHECKPOINT_VERSION, "graph": self.graph_key, "digest": self.digest, "nodes": {
            nid: {"status": str(rec.status), "attempts": rec.attempts,
                  "result": serialize_result(rec.result) if rec.result is not None else None,
                  "diagnosis": rec.diagnosis.to_json() if rec.diagnosis is not None else None}
            for nid, rec in self.nodes.items()}}


def load_checkpoint(payload: Any, graph: TaskGraph) -> GraphState:
    """Validate ``payload`` against ``graph`` and return the state; raise ``CheckpointError`` on any inconsistency."""
    try:
        size = len(json.dumps(payload, allow_nan=False).encode())
    except (TypeError, ValueError):
        raise CheckpointError("checkpoint is not valid JSON data") from None
    if size > MAX_CHECKPOINT_BYTES:
        raise CheckpointError("checkpoint is too large")
    if not isinstance(payload, Mapping) or set(payload) != _TOP_KEYS:
        raise CheckpointError("checkpoint has unexpected fields")
    if payload["v"] != GRAPH_CHECKPOINT_VERSION:
        raise CheckpointError("unsupported checkpoint version")
    if payload["graph"] != graph.key or payload["digest"] != graph.digest:
        raise CheckpointError("checkpoint belongs to a different or changed graph")
    raw_nodes = payload["nodes"]
    if not isinstance(raw_nodes, Mapping) or set(raw_nodes) != set(graph.ids):
        raise CheckpointError("checkpoint nodes do not match the graph's nodes")

    records: dict[str, NodeRecord] = {}
    for nid in graph.ids:  # graph order: stable error messages
        records[nid] = _load_record(nid, raw_nodes[nid])
    state = GraphState(graph.key, graph.digest, records)
    _check_consistency(graph, state)
    return state


def _load_record(nid: str, raw: Any) -> NodeRecord:
    if not isinstance(raw, Mapping) or set(raw) != _NODE_KEYS:
        raise CheckpointError(f"node '{nid}' record has unexpected fields")
    try:
        status = NodeStatus(raw["status"])
    except ValueError:
        raise CheckpointError(f"node '{nid}' has an invalid status") from None
    attempts = raw["attempts"]
    if not isinstance(attempts, int) or isinstance(attempts, bool) or not 0 <= attempts <= MAX_ATTEMPTS:
        raise CheckpointError(f"node '{nid}' has an invalid attempt count")
    try:
        result = deserialize_result(raw["result"]) if raw["result"] is not None else None
        diagnosis = Diagnosis.from_json(raw["diagnosis"]) if raw["diagnosis"] is not None else None
    except ValueError as exc:
        raise CheckpointError(f"node '{nid}': {exc}") from None
    return NodeRecord(status, attempts, result, diagnosis)


def _check_consistency(graph: TaskGraph, state: GraphState) -> None:
    statuses = state.statuses
    for node in graph.nodes:
        rec = state.nodes[node.id]
        deps_ok = all(statuses[d] is NodeStatus.SUCCEEDED for d in node.depends_on)
        if rec.status is NodeStatus.SUCCEEDED:
            if rec.result is None or rec.result.status is not StepStatus.SUCCEEDED or rec.diagnosis is not None:
                raise CheckpointError(f"node '{node.id}' is marked succeeded without a succeeded result")
            if rec.attempts < 1 or not deps_ok:
                raise CheckpointError(f"node '{node.id}' cannot have succeeded before its dependencies")
            missing = [o for o in node.outputs if o not in rec.result.data]
            if missing:
                raise CheckpointError(f"node '{node.id}' result lacks declared outputs")
        elif rec.status is NodeStatus.FAILED:
            if rec.diagnosis is None or rec.diagnosis.kind == "dependency" or rec.attempts < 1 or not deps_ok:
                raise CheckpointError(f"node '{node.id}' failure record is inconsistent")
            if rec.result is not None and rec.result.status is not StepStatus.FAILED:
                raise CheckpointError(f"node '{node.id}' failure record is inconsistent")
        elif rec.status is NodeStatus.BLOCKED:
            if rec.diagnosis is None or rec.diagnosis.kind != "dependency" or rec.result is not None or deps_ok:
                raise CheckpointError(f"node '{node.id}' blocked record is inconsistent")
        else:  # PENDING / SKIPPED: never started
            if rec.result is not None or rec.diagnosis is not None or rec.attempts != 0:
                raise CheckpointError(f"node '{node.id}' was not started but has a result")
