"""The single place where built-in extensions are registered.

To add an agent/workflow/tool: implement it, then add one line here (or call ``registries.*.add`` from
your own bootstrap). ``build_default_registries`` validates cross-references so a workflow can never
reference a missing agent at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass

from forge_control.agents.builtin import BUILTIN_AGENTS
from forge_control.agents.examples.security_auditor import SecurityAuditorAgent
from forge_control.agents.registry import AgentRegistry
from forge_control.registry.base import RegistryError
from forge_control.tools.registry import ToolRegistry
from forge_control.workflows.builtin import BUILTIN_WORKFLOWS
from forge_control.workflows.definition import WorkflowRegistry


@dataclass(frozen=True)
class Registries:
    agents: AgentRegistry
    tools: ToolRegistry
    workflows: WorkflowRegistry

    def validate(self) -> None:
        problems: list[str] = []
        for key, missing in self.agents.missing_tools(self.tools).items():
            problems.append(f"agent {key!r} requires unregistered tools {missing}")
        for key in self.workflows.keys():
            missing_agents = self.workflows.get(key).missing_agents(self.agents)
            if missing_agents:
                problems.append(f"workflow {key!r} references unregistered agents {missing_agents}")
        if problems:
            raise RegistryError("; ".join(problems))


def build_default_registries() -> Registries:
    # Imported here: the intelligence package itself builds on this module's Registries.
    from forge_control.engineering.agents import ENGINEERING_AGENTS
    from forge_control.engineering.proposals import ProposalReader, ProposalStore
    from forge_control.intelligence.access import RepoSnapshotTool
    from forge_control.intelligence.agents import INTELLIGENCE_AGENTS

    agents = AgentRegistry()
    for agent_cls in (*BUILTIN_AGENTS, SecurityAuditorAgent, *INTELLIGENCE_AGENTS, *ENGINEERING_AGENTS):
        agents.add(agent_cls)

    # The repo_snapshot tool is registered unbound (it refuses everything); forge-api binds a per-snapshot
    # instance for each repository analysis. Other repo/static-check tools are registered per run.
    tools = ToolRegistry()
    tools.add(RepoSnapshotTool())
    tools.add(ProposalStore())  # unbound: refuses everything until forge-api binds a job's workspace
    tools.add(ProposalReader())

    workflows = WorkflowRegistry()
    for wf in BUILTIN_WORKFLOWS:
        workflows.add(wf)

    registries = Registries(agents=agents, tools=tools, workflows=workflows)
    registries.validate()
    return registries
