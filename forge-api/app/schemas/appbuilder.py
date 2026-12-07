from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from forge_control.appbuilder import MAX_REQUEST_CHARS
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.ai_providers import ModelId, ProviderKey, ProviderSelection

from app.schemas.tenancy import ProjectOut


def _clean(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be empty")
    return value


class _Selection(BaseModel):
    """Optional provider/model for a build (Phase 2). Omit both to use the server default provider."""

    provider: ProviderKey | None = None
    model: ModelId | None = None

    @model_validator(mode="after")
    def _model_needs_provider(self):
        if self.model is not None and self.provider is None:
            raise ValueError("model requires provider")
        return self

    def selection(self) -> ProviderSelection | None:
        return ProviderSelection(provider=self.provider, model=self.model) if self.provider else None


class AppCreate(_Selection):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=10, max_length=MAX_REQUEST_CHARS)

    _strip = field_validator("name", "prompt")(_clean)


class ChangeRequest(_Selection):
    prompt: str = Field(min_length=3, max_length=MAX_REQUEST_CHARS)
    #: The version the user is looking at. Required once the app has a version (stale requests get 409).
    base_version: int | None = Field(default=None, ge=1)
    #: Optional: an earlier succeeded version whose files the change builds on (default: the current version).
    from_version: int | None = Field(default=None, ge=1)

    _strip = field_validator("prompt")(_clean)


class RebuildRequest(_Selection):
    """Rebuild a failed (or cancelled) latest version, optionally with another provider. Creates a NEW version."""


class RestoreRequest(BaseModel):
    base_version: int = Field(ge=1)


class ApprovalRequest(BaseModel):
    """A reviewer's decision on one succeeded version. It records sign-off only: nothing is executed or deployed."""

    decision: Literal["approved", "changes_requested"]
    note: str | None = Field(default=None, max_length=2000)
    #: Rejected with 409 when the version's current decision differs (another reviewer decided meanwhile).
    expected: Literal["approved", "changes_requested", "pending"] | None = None

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class ApprovalOut(BaseModel):
    version: int
    decision: Literal["approved", "changes_requested", "pending"]
    note: str | None
    by: str | None
    at: datetime | None


class AgentInfo(BaseModel):
    stages: list[str]
    ai_review: bool
    max_improve_rounds: int
    max_model_calls: int


class PreviewInfo(BaseModel):
    provider: str
    available: bool
    reason: str
    missing: list[str]


class StatusOut(BaseModel):
    mode: Literal["ai", "demo"]
    provider: str
    model: str | None
    requested_provider: str
    configuration_message: str | None
    stack: str
    preview_available: bool
    preview_message: str
    max_requests_per_hour: int
    agent: AgentInfo
    preview: PreviewInfo


class VersionSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    kind: str
    status: str
    prompt: str
    base_version: int | None
    source_version: int | None
    summary: str | None
    provider: str | None
    model: str | None
    simulated: bool
    error: str | None
    changed_paths: list[str]
    deleted_paths: list[str]
    created_at: datetime
    finished_at: datetime | None
    stage: str | None
    progress: int
    model_calls: int
    #: The provider/model requested for this build (None = server default).
    selection: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _selection_from_usage(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data
        usage = getattr(data, "usage", None)
        out = {name: getattr(data, name) for name in cls.model_fields if name != "selection" and hasattr(data, name)}
        sel = usage.get("selection") if isinstance(usage, dict) else None
        out["selection"] = sel if isinstance(sel, dict) else None
        return out


class FileOut(BaseModel):
    path: str
    content: str
    size: int


class VersionOut(VersionSummaryOut):
    files: list[FileOut]
    requirements: list[dict[str, Any]]
    plan: dict[str, Any] | None
    inspection: list[dict[str, Any]]
    review: list[dict[str, Any]]
    improved: bool
    approval: ApprovalOut


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    stage: str
    kind: str
    level: Literal["info", "warning", "error"]
    message: str
    data: dict[str, Any]
    simulated: bool
    created_at: datetime


class EventPage(BaseModel):
    events: list[EventOut]
    #: Pass back as ``after``: the last returned seq, or the ``after`` given when nothing new was returned.
    next_after: int
    #: The version is no longer queued or running, so no further events will be written.
    done: bool


class PreviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    status: Literal["blocked", "queued", "starting", "running", "stopped", "failed", "expired"]
    provider: str
    reason: str | None
    missing: list[str]
    url: str | None
    created_at: datetime
    expires_at: datetime | None


class AppOut(BaseModel):
    project: ProjectOut
    current_version: int | None
    active_version: int | None
    versions: list[VersionSummaryOut]


class AppListItem(BaseModel):
    project: ProjectOut
    latest: VersionSummaryOut


class AppCreated(BaseModel):
    project: ProjectOut
    version: VersionSummaryOut
