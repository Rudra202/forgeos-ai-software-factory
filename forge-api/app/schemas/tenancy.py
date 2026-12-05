from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import StringConstraints

from app.schemas.auth import Email
from app.schemas.common import InputModel, Name, OutputModel

Description500 = Annotated[str, StringConstraints(max_length=500)]
Description2000 = Annotated[str, StringConstraints(max_length=2000)]
Role = Literal["owner", "editor", "viewer"]


class WorkspaceCreate(InputModel):
    name: Name
    description: Description500 = ""


class WorkspaceUpdate(InputModel):
    name: Name | None = None
    description: Description500 | None = None


class WorkspaceOut(OutputModel):
    id: uuid.UUID
    name: str
    description: str
    owner_id: uuid.UUID
    role: Role
    project_count: int | None = None
    created_at: datetime
    updated_at: datetime


class MemberAdd(InputModel):
    email: Email
    #: Ownership cannot be granted through this endpoint.
    role: Literal["editor", "viewer"] = "viewer"


class MemberOut(OutputModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: Role


class ProjectCreate(InputModel):
    name: Name
    description: Description2000 = ""


class ProjectUpdate(InputModel):
    name: Name | None = None
    description: Description2000 | None = None
    status: Literal["active", "archived"] | None = None


class ProjectOut(OutputModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str
    status: str
    role: Role
    created_at: datetime
    updated_at: datetime


class AuditEntryOut(OutputModel):
    id: int
    action: str
    actor_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]
    created_at: datetime
