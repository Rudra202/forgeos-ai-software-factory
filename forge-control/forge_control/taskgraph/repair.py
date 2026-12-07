"""Controlled repair: proposals derived from diagnoses, applied only with an explicit, matching approval.

``propose_repairs`` is pure: it returns ``RepairProposal`` objects and changes nothing. Nothing in this package
calls ``apply_repair``; a caller must pass a ``RepairApproval`` naming the exact proposal (id + content digest), the
graph it was made for, and who approved it. Allowed changes are deliberately narrow (rerun, more attempts, a longer
timeout) or ``manual`` (a human must act; the graph is unchanged). No change can add nodes, agents, tools,
permissions or inputs, so a repair can never widen what the graph is allowed to do.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Literal

from forge_control.taskgraph.diagnosis import Diagnosis
from forge_control.taskgraph.model import MAX_ATTEMPTS, MAX_TIMEOUT_S, RetryPolicy, TaskGraph
from forge_control.taskgraph.scheduler import NodeStatus
from forge_control.taskgraph.state import GraphState

ChangeKind = Literal["rerun", "raise_attempts", "raise_timeout", "manual"]


class RepairError(ValueError):
    """The proposal does not fit this graph/state."""


class RepairNotApproved(PermissionError):
    """No valid approval for this exact proposal: nothing was changed."""


@dataclass(frozen=True)
class RepairChange:
    kind: ChangeKind
    node_id: str
    #: New ``max_attempts`` (raise_attempts) or ``timeout_s`` (raise_timeout); None otherwise.
    value: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "node_id": self.node_id, "value": self.value}


@dataclass(frozen=True)
class RepairProposal:
    graph_digest: str
    node_id: str
    diagnosis: Diagnosis
    change: RepairChange
    #: The failed node plus every node that would run again because of it.
    affected_nodes: tuple[str, ...]
    rationale: str
    #: Always False: proposals are advice. Present in the JSON so no consumer mistakes one for an applied change.
    applied: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"graph_digest": self.graph_digest, "node_id": self.node_id, "diagnosis": self.diagnosis.to_json(),
                "change": self.change.to_json(), "affected_nodes": list(self.affected_nodes),
                "rationale": self.rationale, "applied": self.applied}

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def id(self) -> str:
        return f"repair-{self.node_id}-{self.digest[:12]}"


@dataclass(frozen=True)
class RepairApproval:
    """An explicit human decision for one proposal. Must match the proposal's id and digest exactly."""

    proposal_id: str
    proposal_digest: str
    approved_by: str
    approved: bool = True


def propose_repairs(graph: TaskGraph, state: GraphState) -> list[RepairProposal]:
    """One proposal per failed node (blocked nodes are covered by their root failure), in graph order."""
    if state.digest != graph.digest:
        raise RepairError("state belongs to a different graph")
    proposals = []
    for node in graph.nodes:
        rec = state.nodes[node.id]
        if rec.status is not NodeStatus.FAILED or rec.diagnosis is None:
            continue
        change, why = _suggest(node.retry, node.id, rec.diagnosis)
        proposals.append(RepairProposal(graph.digest, node.id, rec.diagnosis, change,
                                        (node.id, *graph.descendants([node.id])), why))
    return proposals


def _suggest(policy: RetryPolicy, node_id: str, d: Diagnosis) -> tuple[RepairChange, str]:
    if d.kind == "timeout":
        if policy.timeout_s < MAX_TIMEOUT_S:
            new = min(policy.timeout_s * 2, MAX_TIMEOUT_S)
            return RepairChange("raise_timeout", node_id, new), f"Timed out; allow {new:g} s per attempt and resume."
        return RepairChange("rerun", node_id), "Timed out at the maximum limit; resume later."
    if d.kind == "model" and d.retryable:
        if policy.max_attempts < MAX_ATTEMPTS:
            new = min(policy.max_attempts + 2, MAX_ATTEMPTS)
            return (RepairChange("raise_attempts", node_id, new),
                    f"Transient model failure ({d.error_kind}); allow {new} attempts and resume.")
        return RepairChange("rerun", node_id), f"Transient model failure ({d.error_kind}); resume later."
    if d.kind == "model":
        return (RepairChange("manual", node_id),
                f"Model call failed ({d.error_kind}) and will not succeed as is: check the provider configuration or "
                "choose another provider, then resume.")
    if d.kind == "validation":
        return RepairChange("manual", node_id), "The agent's output broke its contract: fix the agent or the node's declared outputs."
    return RepairChange("manual", node_id), "Internal failure: investigate the agent before resuming."


def apply_repair(graph: TaskGraph, state: GraphState, proposal: RepairProposal,
                 approval: RepairApproval | None) -> tuple[TaskGraph, GraphState]:
    """Apply an approved proposal; return the changed graph and a state ready to resume with it.

    Raises ``RepairNotApproved`` without a valid, matching approval and ``RepairError`` if the proposal is stale.
    """
    if not isinstance(approval, RepairApproval) or approval.approved is not True:
        raise RepairNotApproved("repair proposals are never applied without an explicit approval")
    if not isinstance(approval.approved_by, str) or not approval.approved_by.strip():
        raise RepairNotApproved("the approval does not say who approved it")
    if approval.proposal_id != proposal.id or approval.proposal_digest != proposal.digest:
        raise RepairNotApproved("the approval is for a different proposal")
    if proposal.graph_digest != graph.digest or state.digest != graph.digest:
        raise RepairError("the proposal was made for a different version of this graph")
    rec = state.nodes.get(proposal.node_id)
    if rec is None or rec.status is not NodeStatus.FAILED:
        raise RepairError("the proposal's node is no longer failed")
    if (proposal.node_id, *graph.descendants([proposal.node_id])) != proposal.affected_nodes:
        raise RepairError("the proposal's affected nodes do not match the graph")

    change = proposal.change
    node = graph.node(change.node_id)
    if change.kind == "raise_attempts":
        if change.value is None or not node.retry.max_attempts < int(change.value) <= MAX_ATTEMPTS:
            raise RepairError("invalid attempt count")
        node = replace(node, retry=replace(node.retry, max_attempts=int(change.value)))
    elif change.kind == "raise_timeout":
        if change.value is None or not node.retry.timeout_s < float(change.value) <= MAX_TIMEOUT_S:
            raise RepairError("invalid timeout")
        node = replace(node, retry=replace(node.retry, timeout_s=float(change.value)))
    elif change.kind not in ("rerun", "manual"):
        raise RepairError(f"unsupported change {change.kind!r}")

    new_graph = TaskGraph(graph.key, tuple(node if n.id == node.id else n for n in graph.nodes))
    resumed = state.for_resume()
    resumed.digest = new_graph.digest  # only the failed node's retry policy changed; it re-runs anyway
    return new_graph, resumed
