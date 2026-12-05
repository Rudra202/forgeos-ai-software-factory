from __future__ import annotations

from pydantic import BaseModel


class AgentOut(BaseModel):
    key: str
    name: str
    description: str
    capabilities: list[str]
    required_tools: list[str]
    version: str


class WorkflowStepOut(BaseModel):
    key: str
    title: str
    agent_key: str
    requires_approval: bool
    on_error: str


class WorkflowOut(BaseModel):
    key: str
    name: str
    description: str
    version: str
    steps: list[WorkflowStepOut]


class PlatformOut(BaseModel):
    """What the platform is actually wired to, so the UI can label simulated behaviour honestly."""

    llm_provider: str
    llm_simulated: bool
    decision_engine: str
    decision_simulated: bool
    execution_mode: str
    executes_code: bool
    execution_note: str
