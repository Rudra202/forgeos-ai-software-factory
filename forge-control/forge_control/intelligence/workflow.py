"""The ``repository_intelligence`` workflow: the six agents in order, on the existing ``WorkflowEngine``.

Kept in its own registry (``build_intelligence_registries``) so it can't be started as an ordinary project run
(it needs a snapshot tool bound by forge-api). Every step is granted only ``repo:read``; a failing agent does not
stop the others (``on_error="continue"``).
"""

from __future__ import annotations

from forge_control.agents.registry import AgentRegistry
from forge_control.intelligence.access import RepoSnapshotTool
from forge_control.intelligence.agents import INTELLIGENCE_AGENTS
from forge_control.registry.bootstrap import Registries
from forge_control.tools.registry import ToolRegistry
from forge_control.workflows.definition import StepDef, WorkflowDefinition, WorkflowRegistry

READ = frozenset({"repo:read"})

INTELLIGENCE_WORKFLOW = WorkflowDefinition(
    key="repository_intelligence",
    name="Repository intelligence",
    description="Static, evidence-backed analysis of one repository snapshot.",
    version="1",
    steps=(
        StepDef(key="explore", agent_key="repository_explorer", title="Repository structure", granted_permissions=READ,
                on_error="continue"),
        StepDef(key="architecture", agent_key="architecture_analyst", title="Architecture", granted_permissions=READ,
                on_error="continue"),
        StepDef(key="dependencies", agent_key="dependency_analyst", title="Dependencies", granted_permissions=READ,
                on_error="continue", params={"max_findings": 600}),
        StepDef(key="code", agent_key="code_understanding", title="Code understanding", granted_permissions=READ,
                on_error="continue"),
        StepDef(key="tests", agent_key="test_analyst", title="Tests", granted_permissions=READ, on_error="continue"),
        StepDef(key="docs", agent_key="documentation_analyst", title="Documentation", granted_permissions=READ,
                on_error="continue"),
    ),
)


def build_intelligence_registries(tool: RepoSnapshotTool | None = None) -> Registries:
    agents = AgentRegistry()
    for cls in INTELLIGENCE_AGENTS:
        agents.add(cls)
    tools = ToolRegistry()
    tools.add(tool or RepoSnapshotTool())
    workflows = WorkflowRegistry()
    workflows.add(INTELLIGENCE_WORKFLOW)
    registries = Registries(agents=agents, tools=tools, workflows=workflows)
    registries.validate()
    return registries
