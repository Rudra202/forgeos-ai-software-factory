from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class AgentOut(BaseModel):
    key: str
    name: str
    description: str
    capabilities: list[str]
    required_tools: list[str]
    version: str
    #: How the agent uses the model gateway: model (its output is a model call), model_reasoning (evidence-backed
    #: result plus model reasoning when AI is enabled) or runner (never calls a model).
    ai_mode: Literal["model", "model_reasoning", "runner"]


class WorkflowStepOut(BaseModel):
    key: str
    title: str
    agent_key: str
    requires_approval: bool
    on_error: str
    max_retries: int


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
    llm_fallback_reason: str | None
    #: The provider asked for in configuration, the model in use (None for mock) and whether engineering patch
    #: generation calls the provider at all (off: patches are labelled placeholders and no model call is made).
    llm_requested: str = "mock"
    llm_model: str | None = None
    ai_patch_generation: bool = False
    decision_engine: str
    decision_simulated: bool
    decision_fallback_reason: str | None
    execution_mode: str
    executes_code: bool
    execution_note: str
