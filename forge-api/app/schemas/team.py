"""Team management and the workspace activity feed (Phase 6 foundations; no schema changes)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from app.schemas.common import InputModel, OutputModel

#: Where a feed item comes from. Runs and App Builder builds appear once each (their record), not once per log line.
ActivitySource = Literal["audit", "run", "engineering", "app"]


class MemberRoleUpdate(InputModel):
    #: Ownership cannot be granted here either (same rule as adding a member).
    role: Literal["editor", "viewer"]


class ActivityProject(OutputModel):
    id: uuid.UUID
    name: str


class ActivityActor(OutputModel):
    id: uuid.UUID
    display_name: str


class ActivityItem(OutputModel):
    #: Stable across pages: ``<source>:<record id>``.
    id: str
    source: ActivitySource
    #: audit: the action (``workspace.member_add``); run: ``run``; engineering: the event kind (``plan_created``);
    #: app: the build kind (``generate`` / ``modify`` / ``restore``).
    kind: str
    #: The record's current status (runs, App Builder versions); None for audit and engineering events.
    status: str | None = None
    #: Short subject: workflow key, engineering task title or ``v3``.
    label: str | None = None
    created_at: datetime
    project: ActivityProject | None = None
    actor: ActivityActor | None = None
    target_type: str | None = None
    target_id: str | None = None
    #: Scalar, allow-listed details only (never IP addresses, notes, prompts or error text).
    details: dict[str, Any] = {}


class ActivityPage(OutputModel):
    items: list[ActivityItem]
    #: Pass as ``cursor`` for the next (older) page; None when there is nothing older.
    next_cursor: str | None = None
