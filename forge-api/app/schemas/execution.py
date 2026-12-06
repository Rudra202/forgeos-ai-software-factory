"""Execution and patch application DTOs. No filesystem path, environment value or host configuration is ever returned."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints

from app.schemas.common import InputModel, OutputModel

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class CapabilitiesOut(OutputModel):
    provider: str
    available: bool
    validated: bool
    can_execute: bool
    reason: str
    isolation: dict[str, bool]
    required_isolation: list[str]
    static_validation_only: bool


class LimitsIn(InputModel):
    timeout_s: int = Field(ge=1, le=1800)
    memory_mb: int = Field(ge=64, le=8192)
    cpus: float = Field(ge=0.1, le=4)
    pids: int = Field(ge=16, le=4096)


class PolicyIn(InputModel):
    expected_version: int = Field(ge=0)
    commands: list[Annotated[str, StringConstraints(max_length=32)]] = Field(min_length=1, max_length=10)
    limits: LimitsIn
    disk_mb: int = Field(ge=16, le=8192)
    max_log_bytes: int = Field(ge=4096, le=4 * 1024 * 1024)
    env: list[Annotated[str, StringConstraints(max_length=64)]] = Field(default_factory=list, max_length=20)


class PolicyOut(OutputModel):
    version: int
    commands: list[str]
    available_commands: list[str]
    limits: dict[str, Any]
    disk_mb: int
    max_log_bytes: int
    network: str
    env: list[str]
    allowed_env: list[str]
    dependencies: dict[str, Any]


class WorkingCopyFileOut(OutputModel):
    path: str
    deleted: bool
    sha256: str | None
    size: int | None
    application_id: uuid.UUID | None


class ExecutionJobOut(OutputModel):
    id: uuid.UUID
    kind: str
    status: str
    command_key: str | None
    timeout_s: int
    cancel_requested: bool
    executed_code: bool
    exit_code: int | None
    resource_usage: dict[str, Any]
    log_bytes: int
    attempts: int
    error: str | None
    summary: str | None
    application_id: uuid.UUID | None
    rollback_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class WorkingCopyOut(OutputModel):
    id: uuid.UUID
    snapshot_id: uuid.UUID | None
    commit_sha: str
    status: str
    version: int
    created_at: datetime
    updated_at: datetime
    files: list[WorkingCopyFileOut]
    active_job: ExecutionJobOut | None


class WorkingCopyFileContentOut(OutputModel):
    path: str
    source: Literal["working_copy", "snapshot"]
    deleted: bool
    content: str | None
    sha256: str | None


class ApplicationRequest(InputModel):
    patch_version: int = Field(ge=1)
    #: The fingerprint the person saw and confirms; must equal the approved patch digest.
    patch_digest: Digest
    confirm: Literal["apply"]
    client_request_id: uuid.UUID | None = None


class AppliedFileOut(OutputModel):
    path: str
    change_type: str
    before_sha256: str | None
    before_source: str
    after_sha256: str | None


class RollbackOut(OutputModel):
    id: uuid.UUID
    status: str
    reason: str | None
    problems: list[Any]
    created_at: datetime
    finished_at: datetime | None


class ApplicationOut(OutputModel):
    id: uuid.UUID
    working_copy_id: uuid.UUID
    plan_version: int
    patch_version: int
    patch_digest: str
    approval_id: uuid.UUID
    status: str
    error: str | None
    problems: list[Any]
    checks: list[Any]
    created_at: datetime
    applied_at: datetime | None
    rolled_back_at: datetime | None


class ApplicationDetailOut(ApplicationOut):
    files: list[AppliedFileOut]
    rollbacks: list[RollbackOut]


class ApplicationCreatedOut(OutputModel):
    application: ApplicationOut
    job: ExecutionJobOut | None


class RollbackRequest(InputModel):
    confirm: Literal["rollback"]


class RollbackCreatedOut(OutputModel):
    rollback: RollbackOut
    job: ExecutionJobOut


class ExecutionRequest(InputModel):
    command: Annotated[str, StringConstraints(max_length=32)]
    client_request_id: uuid.UUID | None = None


class LogOut(OutputModel):
    seq: int
    stream: str
    message: str
    created_at: datetime


class LogPageOut(OutputModel):
    logs: list[LogOut]
    next_after: int | None
