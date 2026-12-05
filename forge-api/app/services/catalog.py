"""Bridge from forge-control registries to API DTOs.

The registries are built once at startup from ``forge_control.registry.bootstrap``. forge-api reads
them; it never reaches into agent internals.
"""

from __future__ import annotations

from forge_control.registry.bootstrap import Registries

from app.core.config import Settings
from app.schemas.catalog import AgentOut, PlatformOut, WorkflowOut, WorkflowStepOut

_EXECUTION_NOTES = {
    "disabled": "Execution disabled: no repository code is run.",
    "static": "Static validation only: files are parsed, never executed.",
    "docker": "Docker sandbox (unvalidated on this machine): not a proven security boundary.",
}


def list_agents(registries: Registries) -> list[AgentOut]:
    return [
        AgentOut(
            key=s.key, name=s.name, description=s.description, capabilities=sorted(s.capabilities),
            required_tools=sorted(s.required_tools), version=s.version,
        )
        for s in registries.agents.specs()
    ]


def list_workflows(registries: Registries) -> list[WorkflowOut]:
    out = []
    for key in registries.workflows.keys():
        wf = registries.workflows.get(key)
        out.append(
            WorkflowOut(
                key=wf.key, name=wf.name, description=wf.description, version=wf.version,
                steps=[
                    WorkflowStepOut(key=s.key, title=s.title, agent_key=s.agent_key,
                                    requires_approval=s.requires_approval, on_error=s.on_error)
                    for s in wf.steps
                ],
            )
        )
    return out


def platform_info(settings: Settings) -> PlatformOut:
    return PlatformOut(
        llm_provider=settings.llm_provider,
        llm_simulated=settings.llm_provider == "mock",
        decision_engine=settings.decision_engine,
        decision_simulated=settings.decision_engine == "mock",
        execution_mode=settings.execution_mode,
        executes_code=settings.execution_mode == "docker",
        execution_note=_EXECUTION_NOTES[settings.execution_mode],
    )
