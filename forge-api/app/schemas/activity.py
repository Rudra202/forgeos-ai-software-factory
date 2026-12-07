from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.runs import RunSummaryOut


class CurrentStepOut(BaseModel):
    step_key: str
    title: str
    agent_key: str
    status: str


class RunFeedItemOut(RunSummaryOut):
    project_name: str
    workspace_id: uuid.UUID
    workspace_name: str
    current_step: CurrentStepOut | None


class AgentActiveStepOut(BaseModel):
    run_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    workflow_key: str
    step_key: str
    step_title: str
    status: Literal["running", "awaiting_approval"]
    since: datetime | None


class AgentActivityItemOut(BaseModel):
    agent_key: str
    active: list[AgentActiveStepOut]
    counts: dict[str, int]
    last_activity_at: datetime | None


class AgentActivityOut(BaseModel):
    window_days: int
    source: Literal["workflow_runs"]
    generated_at: datetime
    agents: list[AgentActivityItemOut]
