"""Bridge from forge-control registries and selections to API DTOs."""

from __future__ import annotations

from forge_control.agents.reasoning import ai_mode
from forge_control.decisions import DecisionSelection
from forge_control.providers import ProviderSelection
from forge_control.registry.bootstrap import Registries

from app.core.config import Settings
from app.schemas.catalog import AgentOut, PlatformOut, WorkflowOut, WorkflowStepOut

_EXECUTION_NOTES = {
    "disabled": "Execution disabled: no repository code is run.",
    "static": "Static validation is not available yet; execution stays disabled and no code is run.",
    "docker": "Docker runner is unvalidated and not enabled; execution stays disabled and no code is run.",
}


def list_agents(registries: Registries) -> list[AgentOut]:
    return [
        AgentOut(
            key=s.key, name=s.name, description=s.description, capabilities=sorted(s.capabilities),
            required_tools=sorted(s.required_tools), version=s.version, ai_mode=ai_mode(registries.agents.get(s.key)),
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
                    WorkflowStepOut(key=s.key, title=s.title, agent_key=s.agent_key, requires_approval=s.requires_approval,
                                    on_error=s.on_error, max_retries=s.max_retries)
                    for s in wf.steps
                ],
            )
        )
    return out


def platform_info(settings: Settings, provider: ProviderSelection, decisions: DecisionSelection) -> PlatformOut:
    return PlatformOut(
        llm_provider=provider.active,
        llm_simulated=provider.simulated,
        llm_fallback_reason=provider.fallback_reason,
        llm_requested=provider.requested,
        llm_model=None if provider.simulated else getattr(provider.provider, "model", None),
        ai_patch_generation=bool(settings.engineering_use_llm),
        decision_engine=decisions.active,
        decision_simulated=decisions.simulated,
        decision_fallback_reason=decisions.fallback_reason,
        execution_mode="disabled",
        executes_code=False,
        execution_note=_EXECUTION_NOTES[settings.execution_mode],
    )
