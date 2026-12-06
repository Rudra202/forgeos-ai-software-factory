from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import StringConstraints

from app.schemas.common import InputModel, OutputModel

Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.-]{1,63}$")]


class RunCreate(InputModel):
    workflow_key: Key
    task: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=10_000)]


class ApprovalDecisionIn(InputModel):
    #: Must name the step currently awaiting approval (guards against approving a stale view).
    step_key: Key
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class RejectionIn(ApprovalDecisionIn):
    comment: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class StepOut(OutputModel):
    id: uuid.UUID
    position: int
    step_key: str
    agent_key: str
    title: str
    requires_approval: bool
    status: str
    attempts: int
    #: {"params": {...}, "previous_steps": [{"step_key", "status"}]}; null for steps not started yet.
    input: dict[str, Any] | None
    summary: str | None
    output: dict[str, Any] | None
    error: str | None
    simulated: bool
    started_at: datetime | None
    finished_at: datetime | None


class ApprovalRecordOut(OutputModel):
    step_key: str
    decision: str
    comment: str
    user_id: uuid.UUID
    user_display_name: str
    created_at: datetime


class RunSummaryOut(OutputModel):
    id: uuid.UUID
    project_id: uuid.UUID
    workflow_key: str
    task: str
    status: str
    provider: str
    provider_simulated: bool
    error: str | None
    retry_count: int
    last_retried_at: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunDetailOut(RunSummaryOut):
    workflow_version: str
    current_step_index: int
    decision: dict[str, Any] | None
    cancel_requested: bool
    #: How many times a failed run may be retried in total (compare with ``retry_count``).
    retry_limit: int
    role: str
    steps: list[StepOut]
    approvals: list[ApprovalRecordOut]


class RunEventOut(OutputModel):
    id: int
    step_key: str | None
    level: str
    message: str
    created_at: datetime
