"""Task graphs (Phase 5 foundations): dependency-aware coordination of specialist agents.

Builds on the existing contracts (``Agent``, ``AgentRegistry``, ``StepResult``, ``ExecutionContext``) and
``forge_control.checkpoint``; ``workflows.engine`` is reused, not changed. Not yet wired into forge-api.
"""

from forge_control.taskgraph.diagnosis import FAILURE_KINDS, Diagnosis
from forge_control.taskgraph.model import (
    MAX_NODES,
    GraphValidationError,
    RetryPolicy,
    TaskGraph,
    TaskNode,
    graph_from_json,
)
from forge_control.taskgraph.repair import (
    RepairApproval,
    RepairChange,
    RepairError,
    RepairNotApproved,
    RepairProposal,
    apply_repair,
    propose_repairs,
)
from forge_control.taskgraph.runner import MAX_EDGE_BYTES, GraphHooks, GraphRun, GraphRunner
from forge_control.taskgraph.scheduler import NodeStatus, next_batch, ready_nodes, topological_order
from forge_control.taskgraph.state import CheckpointError, GraphState, NodeRecord, load_checkpoint

__all__ = [
    "FAILURE_KINDS", "MAX_EDGE_BYTES", "MAX_NODES", "CheckpointError", "Diagnosis", "GraphHooks", "GraphRun",
    "GraphRunner", "GraphState", "GraphValidationError", "NodeRecord", "NodeStatus", "RepairApproval",
    "RepairChange", "RepairError", "RepairNotApproved", "RepairProposal", "RetryPolicy", "TaskGraph", "TaskNode",
    "apply_repair", "graph_from_json", "load_checkpoint", "next_batch", "propose_repairs", "ready_nodes",
    "topological_order",
]
