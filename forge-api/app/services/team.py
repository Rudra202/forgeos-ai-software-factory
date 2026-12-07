"""Team management and the workspace activity feed (Phase 6 foundations).

Built only on existing tables: ``workspace_members`` (roles), ``audit_logs``, ``workflow_runs``,
``engineering_task_events`` and ``app_versions``. No schema changes.

Authorization follows ``services/tenancy``: a non-member gets 404 (the workspace is undiscoverable), a member without
the role gets 403. Roles are owner > editor > viewer; there is no separate "admin".

* Role change: owner only. The workspace's owner (``workspaces.owner_id``) is never demoted, and an owner is never
  demoted if it would leave the workspace without one. Ownership is never granted here (same rule as adding a member).
  Every change is audited (``workspace.member_role_change``, details ``from``/``to``).
* Activity: any member. Audit rows follow the audit log's own rule: owners see every action (bar security
  bookkeeping), editors and viewers only ``MEMBER_AUDIT_ACTIONS``. One feed merged from four sources, newest first, every query filtered to THIS workspace's
  rows (audit rows by ``workspace_id``; the others through ``projects.workspace_id``). Keyset-paginated with an
  opaque cursor. Details are allow-listed scalars: never IP addresses, prompts, notes, error text or free-text reasons.
"""

from __future__ import annotations

import base64
import heapq
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, DomainError, NotFound
from app.models import (
    AppVersion,
    AuditLog,
    EngineeringTask,
    EngineeringTaskEvent,
    Project,
    User,
    WorkflowRun,
    WorkspaceMember,
)
from app.repositories import tenancy as repo
from app.services import audit
from app.services.tenancy import MEMBER_LOOKUP_FAILED, workspace_access

ROLE_CHANGE = "workspace.member_role_change"
SOURCES = ("audit", "run", "engineering", "app")
MAX_LIMIT = 100
#: Security bookkeeping, not team activity: hidden from everyone in the feed (owners still have GET .../audit).
HIDDEN_AUDIT_ACTIONS = (MEMBER_LOOKUP_FAILED,)
#: The audit log itself is owner-only (GET /workspaces/{id}/audit). Editors and viewers see only these collaboration
#: actions; any other action, including ones added later, stays owner-only by default.
MEMBER_AUDIT_ACTIONS = (
    "workspace.create", "workspace.update", "workspace.member_add", "workspace.member_remove", ROLE_CHANGE,
    "project.create", "project.update", "project.delete", "appbuilder.approval",
)
#: Detail keys a member may see. Everything else (ip, note, prompt, reason, error, selection, ...) is dropped.
SAFE_DETAILS = frozenset({
    "role", "from", "to", "self", "decision", "version", "name", "fields", "status",
    "job_kind", "plan_version", "patch_version", "files", "findings", "failed_checks", "requirements",
    "file_changes", "resumed_from", "provider", "command", "simulated", "generator",
})
MAX_DETAIL_TEXT = 120


class InvalidCursor(DomainError):
    status_code = 422


# --- roles ----------------------------------------------------------------------------------------------------------

async def change_role(db: AsyncSession, user: User, workspace_id: uuid.UUID, member_id: uuid.UUID, role: str,
                      ip: str | None) -> tuple[User, str]:
    access = await workspace_access(db, user, workspace_id, "owner")
    if member_id == access.workspace.owner_id:
        raise Conflict("The workspace owner's role cannot be changed")
    # Lock the workspace's owner rows so two concurrent demotions cannot both pass the last-owner check.
    owners = (await db.execute(select(WorkspaceMember.user_id)
                               .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")
                               .with_for_update())).scalars().all()
    membership = await repo.get_membership(db, workspace_id, member_id)
    if membership is None:
        raise NotFound("Member not found")
    member = await db.get(User, member_id)
    if member is None:  # pragma: no cover - membership rows cascade with their user
        raise NotFound("Member not found")
    previous = membership.role
    if previous == role:
        return member, role
    if previous == "owner" and len([o for o in owners if o != member_id]) == 0:
        raise Conflict("A workspace must keep at least one owner")
    membership.role = role
    audit.record(db, ROLE_CHANGE, actor_id=user.id, ip=ip, workspace_id=workspace_id, target_type="user",
                 target_id=member_id, details={"from": previous, "to": role})
    await db.commit()
    return member, role


# --- activity feed --------------------------------------------------------------------------------------------------

def encode_cursor(created_at: datetime, source: str, ref: Any) -> str:
    raw = f"{created_at.isoformat()}|{source}|{ref}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str, Any]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        stamp, source, ref = raw.split("|", 2)
        created_at = datetime.fromisoformat(stamp)
        if created_at.tzinfo is None or source not in SOURCES:
            raise ValueError(source)
        return created_at, source, _native_ref(source, ref)
    except (ValueError, UnicodeDecodeError):
        raise InvalidCursor("Invalid activity cursor") from None


def _native_ref(source: str, ref: str) -> Any:
    """Record ids compared as the database compares them: bigint for audit/engineering, uuid for runs/versions."""
    return int(ref) if source in ("audit", "engineering") else uuid.UUID(ref)


def _safe(details: Any) -> dict[str, Any]:
    if not isinstance(details, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in details.items():
        if key not in SAFE_DETAILS:
            continue
        if isinstance(value, (bool, int, float)) or value is None:
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:MAX_DETAIL_TEXT]
        elif isinstance(value, list) and all(isinstance(v, str) for v in value):
            out[key] = [v[:MAX_DETAIL_TEXT] for v in value[:20]]
    return out


def _older(ts_col: Any, id_col: Any, source: str, cursor: tuple[datetime, str, Any] | None) -> Any:
    """Rows of ``source`` strictly after the cursor in (created_at DESC, source DESC, id DESC) order."""
    if cursor is None:
        return None
    c_ts, c_source, c_ref = cursor
    if source < c_source:
        return ts_col <= c_ts
    if source > c_source:
        return ts_col < c_ts
    return or_(ts_col < c_ts, and_(ts_col == c_ts, id_col < c_ref))


async def _fetch(db: AsyncSession, source: str, workspace_id: uuid.UUID, limit: int,
                 cursor: tuple[datetime, str, Any] | None, *, owner: bool) -> list[dict[str, Any]]:
    if source == "audit":
        ts, ident = AuditLog.created_at, AuditLog.id
        stmt = (select(AuditLog.created_at, AuditLog.id, AuditLog.action, AuditLog.actor_id, AuditLog.target_type,
                       AuditLog.target_id, AuditLog.details)
                .where(AuditLog.workspace_id == workspace_id, AuditLog.action.not_in(HIDDEN_AUDIT_ACTIONS)))
        if not owner:
            stmt = stmt.where(AuditLog.action.in_(MEMBER_AUDIT_ACTIONS))
    elif source == "run":
        ts, ident = WorkflowRun.created_at, WorkflowRun.id
        stmt = (select(WorkflowRun.created_at, WorkflowRun.id, WorkflowRun.status, WorkflowRun.workflow_key,
                       WorkflowRun.created_by, WorkflowRun.project_id)
                .join(Project, Project.id == WorkflowRun.project_id).where(Project.workspace_id == workspace_id))
    elif source == "engineering":
        ts, ident = EngineeringTaskEvent.created_at, EngineeringTaskEvent.id
        stmt = (select(EngineeringTaskEvent.created_at, EngineeringTaskEvent.id, EngineeringTaskEvent.kind,
                       EngineeringTaskEvent.actor_id, EngineeringTask.project_id, EngineeringTask.id,
                       EngineeringTask.title, EngineeringTaskEvent.details)
                .join(EngineeringTask, EngineeringTask.id == EngineeringTaskEvent.task_id)
                .join(Project, Project.id == EngineeringTask.project_id).where(Project.workspace_id == workspace_id))
    else:
        ts, ident = AppVersion.created_at, AppVersion.id
        stmt = (select(AppVersion.created_at, AppVersion.id, AppVersion.kind, AppVersion.status, AppVersion.version,
                       AppVersion.created_by, AppVersion.project_id, AppVersion.simulated)
                .join(Project, Project.id == AppVersion.project_id).where(Project.workspace_id == workspace_id))
    if (older := _older(ts, ident, source, cursor)) is not None:
        stmt = stmt.where(older)
    rows = (await db.execute(stmt.order_by(ts.desc(), ident.desc()).limit(limit))).all()
    items = []
    for row in rows:
        if source == "audit":
            created, ref, action, actor, target_type, target_id, details = row
            item = {"kind": action, "actor": actor, "target_type": target_type, "target_id": target_id,
                    "details": _safe(details)}
        elif source == "run":
            created, ref, status, workflow_key, actor, project_id = row
            item = {"kind": "run", "status": status, "label": workflow_key, "actor": actor, "project": project_id,
                    "target_type": "run", "target_id": str(ref)}
        elif source == "engineering":
            created, ref, kind, actor, project_id, task_id, title, details = row
            item = {"kind": kind, "label": title[:120], "actor": actor, "project": project_id,
                    "target_type": "engineering_task", "target_id": str(task_id), "details": _safe(details)}
        else:
            created, ref, kind, status, version, actor, project_id, simulated = row
            item = {"kind": kind, "status": status, "label": f"v{version}", "actor": actor, "project": project_id,
                    "target_type": "app", "target_id": str(project_id), "details": {"simulated": bool(simulated)}}
        items.append({"source": source, "ref": ref, "created_at": created, **item})
    return items


async def activity(db: AsyncSession, user: User, workspace_id: uuid.UUID, *, limit: int = 50,
                   cursor: str | None = None, sources: tuple[str, ...] | None = None) -> dict[str, Any]:
    access = await workspace_access(db, user, workspace_id)
    owner = access.role == "owner"
    limit = max(1, min(limit, MAX_LIMIT))
    position = decode_cursor(cursor) if cursor else None
    chosen = [s for s in SOURCES if not sources or s in sources]
    # Each source returns at most limit+1 rows in feed order; merging them gives the global first limit+1.
    per_source = [await _fetch(db, s, workspace_id, limit + 1, position, owner=owner) for s in chosen]
    key = lambda i: (i["created_at"], i["source"], i["ref"])  # noqa: E731 - feed order (descending)
    merged = list(heapq.merge(*per_source, key=key, reverse=True))[: limit + 1]
    page, more = merged[:limit], len(merged) > limit

    project_ids = {i["project"] for i in page if i.get("project")}
    actor_ids = {i["actor"] for i in page if i.get("actor")}
    projects = dict((await db.execute(select(Project.id, Project.name).where(
        Project.id.in_(project_ids), Project.workspace_id == workspace_id))).all()) if project_ids else {}
    actors = dict((await db.execute(select(User.id, User.display_name).where(User.id.in_(actor_ids)))).all()) \
        if actor_ids else {}

    items = []
    for i in page:
        pid, aid = i.get("project"), i.get("actor")
        items.append({
            "id": f"{i['source']}:{i['ref']}", "source": i["source"], "kind": i["kind"], "status": i.get("status"),
            "label": i.get("label"), "created_at": i["created_at"],
            "project": {"id": pid, "name": projects[pid]} if pid in projects else None,
            "actor": {"id": aid, "display_name": actors[aid]} if aid in actors else None,
            "target_type": i.get("target_type"), "target_id": i.get("target_id"), "details": i.get("details") or {},
        })
    last = page[-1] if page else None
    return {"items": items,
            "next_cursor": encode_cursor(last["created_at"], last["source"], last["ref"]) if more and last else None}

