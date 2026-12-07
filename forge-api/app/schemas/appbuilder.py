from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from forge_control.appbuilder import MAX_REQUEST_CHARS
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.tenancy import ProjectOut


def _clean(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be empty")
    return value


class AppCreate(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=10, max_length=MAX_REQUEST_CHARS)

    _strip = field_validator("name", "prompt")(_clean)


class ChangeRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=MAX_REQUEST_CHARS)
    #: The version the user is looking at. Required once the app has a version (stale requests get 409).
    base_version: int | None = Field(default=None, ge=1)

    _strip = field_validator("prompt")(_clean)


class RestoreRequest(BaseModel):
    base_version: int = Field(ge=1)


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


class VersionSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    kind: str
    status: str
    prompt: str
    base_version: int | None
    summary: str | None
    provider: str | None
    model: str | None
    simulated: bool
    error: str | None
    changed_paths: list[str]
    deleted_paths: list[str]
    created_at: datetime
    finished_at: datetime | None


class FileOut(BaseModel):
    path: str
    content: str
    size: int


class VersionOut(VersionSummaryOut):
    files: list[FileOut]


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
