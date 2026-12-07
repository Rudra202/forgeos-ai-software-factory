"""Engineering execution DTOs. Inputs forbid unknown fields and are size-bounded."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, model_validator

from app.schemas.ai_providers import ModelId, ProviderKey, ProviderSelection
from app.schemas.common import InputModel, OutputModel

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(min_length=1, max_length=10_000)]


class TaskCreate(InputModel):
    title: Title
    description: Description
    client_request_id: uuid.UUID | None = None


class TaskUpdate(InputModel):
    title: Title | None = None
    description: Description | None = None
    expected_version: int = Field(ge=1)


class SelectionFields(InputModel):
    """Optional provider/model for this job (Contract C). Omit both to use the server default."""

    provider: ProviderKey | None = None
    model: ModelId | None = None

    @model_validator(mode="after")
    def _model_needs_provider(self) -> "SelectionFields":
        if self.model is not None and self.provider is None:
            raise ValueError("model requires provider")
        return self

    def selection(self) -> ProviderSelection | None:
        return ProviderSelection(provider=self.provider, model=self.model) if self.provider else None


class PlanRequest(SelectionFields):
    expected_version: int | None = Field(default=None, ge=1)
    client_request_id: uuid.UUID | None = None


class PatchRequest(SelectionFields):
    plan_version: int = Field(ge=1)
    client_request_id: uuid.UUID | None = None


class ReviewRequest(SelectionFields):
    """Body of a review re-run (optional)."""


class RetryRequest(SelectionFields):
    """Body of a job retry (optional). A paused job resumes from its failed step with this provider."""


class FileRevision(InputModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    change_type: Literal["add", "modify", "delete", "revert"]
    content: Annotated[str, StringConstraints(max_length=512 * 1024)] | None = None


class PatchRevision(InputModel):
    files: list[FileRevision] = Field(min_length=1, max_length=20)


class Decision(InputModel):
    plan_version: int = Field(ge=1)
    patch_version: int = Field(ge=1)
    comment: Annotated[str, StringConstraints(max_length=2000)] = ""


class Rejection(Decision):
    comment: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class JobOut(OutputModel):
    id: uuid.UUID
    kind: str
    workflow_key: str
    status: str
    stage: str | None
    progress: int
    attempts: int
    error: str | None
    plan_version: int | None
    patch_version: int | None
    steps: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    #: The provider/model chosen for this job (None = server default).
    selection: dict[str, Any] | None = None
    #: Present when the job paused on a model failure: {failed_step, error_kind, resumable}. Completed results and
    #: proposal snapshots stay server-side.
    checkpoint: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _private_steps(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            data = {name: getattr(data, name) for name in cls.model_fields if hasattr(data, name)}
        steps = data.get("steps") if isinstance(data.get("steps"), dict) else {}
        selection, checkpoint = steps.get("_selection"), steps.get("_checkpoint")
        out = {**data, "steps": {k: v for k, v in steps.items() if not str(k).startswith("_")}}
        out["selection"] = selection if isinstance(selection, dict) else None
        out["checkpoint"] = ({k: checkpoint.get(k) for k in ("failed_step", "error_kind", "error", "resumable", "provider", "model")}
                             if isinstance(checkpoint, dict) else None)
        return out


class ApprovalOut(OutputModel):
    id: uuid.UUID
    decision: str
    plan_version: int
    patch_version: int
    patch_digest: str
    comment: str
    decided_by: uuid.UUID | None
    decided_at: datetime
    invalidated_at: datetime | None
    invalidated_reason: str | None


class TaskSummaryOut(OutputModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    status: str
    version: int
    current_plan_version: int | None
    current_patch_version: int | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class TaskOut(TaskSummaryOut):
    description: str
    cancelled_at: datetime | None
    role: str
    project_status: str
    #: Whether the project has a completed repository snapshot (planning needs one).
    snapshot_available: bool = False
    active_job: JobOut | None
    latest_job: JobOut | None
    decision: ApprovalOut | None


class PlanSummaryOut(OutputModel):
    version: int
    snapshot_id: uuid.UUID | None
    commit_sha: str
    task_version: int
    engine_version: str
    created_at: datetime
    current: bool
    file_changes: int
    requirements: int


class RequirementOut(OutputModel):
    key: str
    kind: str
    origin: str
    text: str
    source: dict[str, Any]


class StepOut(OutputModel):
    key: str
    position: int
    title: str
    layer: str
    complexity: str
    requirement_keys: list[str]
    depends_on: list[str]
    files: list[str]
    risks: list[str]
    tests: list[Any]
    completion_criteria: list[str]
    dependency_evidence: list[Any]


class PlanOut(PlanSummaryOut):
    summary: str
    requirements_list: list[RequirementOut]
    steps: list[StepOut]
    relevant_files: list[Any]
    file_changes_list: list[Any]
    rejected_paths: list[Any]
    test_requirements: list[Any]
    plan_review: list[Any]


class PatchSummaryOut(OutputModel):
    version: int
    plan_version: int | None = None
    parent_version: int | None
    generator: str
    simulated: bool
    summary: str
    digest: str
    base_commit_sha: str
    review_status: str
    created_at: datetime
    current: bool
    file_count: int
    additions: int
    deletions: int


class PatchFileOut(OutputModel):
    path: str
    change_type: str
    base_sha256: str | None
    new_sha256: str | None
    line_ending: str
    additions: int
    deletions: int
    reason: str
    requirement_keys: list[str]
    unit_keys: list[str]
    diff: str
    diff_truncated: bool


class ValidationOut(OutputModel):
    kind: str
    status: str
    summary: str
    details: dict[str, Any]
    executed_code: bool


class PatchOut(PatchSummaryOut):
    notes: list[Any]
    rejected: list[Any]
    files: list[PatchFileOut]
    validation: list[ValidationOut]
    review_counts: dict[str, int]
    freshness: dict[str, Any]


class DiffOut(OutputModel):
    path: str
    change_type: str
    diff: str
    truncated: bool
    #: The proposed file content (None for deletions), for editing a revision. At most 512 KiB.
    new_content: str | None


class FindingOut(OutputModel):
    position: int
    category: str
    severity: str
    status: str
    title: str
    detail: str
    path: str | None
    line_start: int | None
    line_end: int | None
    side: str | None
    evidence: str


class FindingPageOut(OutputModel):
    findings: list[FindingOut]
    next_after: int | None


class EventOut(OutputModel):
    id: int
    kind: str
    actor_id: uuid.UUID | None
    details: dict[str, Any]
    created_at: datetime


class HistoryOut(OutputModel):
    events: list[EventOut]
    next_before: int | None
    jobs: list[JobOut]
    approvals: list[ApprovalOut]


class RevisionOut(OutputModel):
    patch_version: int
    job: JobOut
