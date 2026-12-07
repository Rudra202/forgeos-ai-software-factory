"""Requirements analysis and implementation plans: strict parsing of the model's answer plus the deterministic
demo-mode equivalents.

Shapes (coordination contract §3.1, plus optional keys)::

    requirement = {"id": "R1", "kind": "functional"|"non_functional"|"assumption", "text": str,
                   "category": "purpose"|"feature"|"page"|"data_model"|"design"|"other"}
    plan = {"summary": str, "files": [{"path", "purpose"}], "decisions": [str],
            # optional:
            "purpose": str, "pages": [{"route", "purpose"}], "data_models": [{"name", "fields"}], "design": [str],
            "tasks": [{"id", "title", "files", "depends_on"}], "open_questions": [str], "source": "model"|"demo"}

Every list is capped and every string truncated, so the result is small enough to store and show.
"""

from __future__ import annotations

import json
import re
from typing import Any

from forge_control.appbuilder.files import MAX_FILES, AppFileError, validate_path
from forge_control.appbuilder.generation import GenerationError

MAX_REQUIREMENTS = 30
MAX_ITEMS = 30
MAX_TEXT = 300
MAX_TASKS = 30
KINDS = ("functional", "non_functional", "assumption")
CATEGORIES = ("purpose", "feature", "page", "data_model", "design", "other")
_ROUTE = re.compile(r"^/(?:[A-Za-z0-9_\-\[\]().@]+(?:/[A-Za-z0-9_\-\[\]().@]+)*)?$")
_TASK_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,15}$")
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def load_json_object(text: str, what: str) -> dict[str, Any]:
    candidate = text.strip()
    fenced = _FENCE.match(candidate)
    if fenced:
        candidate = fenced.group(1)
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError:
        raise GenerationError(f"The model's {what} was not valid JSON; nothing was saved.") from None
    if not isinstance(obj, dict):
        raise GenerationError(f"The model's {what} was not a JSON object; nothing was saved.")
    return obj


def _text(value: object, what: str, *, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise GenerationError(f"The model's plan had an invalid {what}; nothing was saved.")
    return " ".join(value.split())[:MAX_TEXT]


def _str_list(value: object, what: str, limit: int = MAX_ITEMS) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise GenerationError(f"The model's plan had an invalid {what} list; nothing was saved.")
    return [" ".join(v.split())[:MAX_TEXT] for v in value if v.strip()][:limit]


def _list(value: object, what: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise GenerationError(f"The model's plan had an invalid {what} list; nothing was saved.")
    return value


def parse_understanding(text: str) -> tuple[list[dict], dict]:
    """Parse the understand+plan answer into (requirements, plan). Raises ``GenerationError`` when malformed."""
    obj = load_json_object(text, "requirements analysis")
    purpose = _text(obj.get("purpose"), "purpose")
    requirements = [{"id": "R1", "kind": "functional", "category": "purpose", "text": purpose}]
    for item in _list(obj.get("requirements"), "requirements")[: MAX_REQUIREMENTS - 1]:
        if not isinstance(item, dict):
            raise GenerationError("The model's plan had an invalid requirement; nothing was saved.")
        kind = item.get("kind") if item.get("kind") in KINDS else "functional"
        category = item.get("category") if item.get("category") in CATEGORIES else "other"
        requirements.append({"id": f"R{len(requirements) + 1}", "kind": kind, "category": category,
                             "text": _text(item.get("text"), "requirement")})

    pages = []
    for item in _list(obj.get("pages"), "pages")[:MAX_ITEMS]:
        route = item.get("route") if isinstance(item, dict) else None
        if not isinstance(route, str) or not _ROUTE.match(route.strip()) or len(route) > 120:
            raise GenerationError("The model's plan had an invalid page route; nothing was saved.")
        pages.append({"route": route.strip(), "purpose": _text(item.get("purpose"), "page purpose", required=False)})
    models = []
    for item in _list(obj.get("data_models"), "data_models")[:MAX_ITEMS]:
        if not isinstance(item, dict):
            raise GenerationError("The model's plan had an invalid data model; nothing was saved.")
        models.append({"name": _text(item.get("name"), "data model name")[:80],
                       "fields": [f[:80] for f in _str_list(item.get("fields"), "fields")]})

    raw_plan = obj.get("plan")
    if not isinstance(raw_plan, dict):
        raise GenerationError("The model's answer had no plan; nothing was saved.")
    files, seen = [], set()
    raw_files = _list(raw_plan.get("files"), "plan files")
    if not raw_files or len(raw_files) > MAX_FILES:
        raise GenerationError(f"The model's plan must list 1 to {MAX_FILES} files; nothing was saved.")
    for item in raw_files:
        if not isinstance(item, dict):
            raise GenerationError("The model's plan had an invalid file entry; nothing was saved.")
        try:
            path = validate_path(item.get("path"))
        except AppFileError as exc:
            raise GenerationError(f"The model's plan named an invalid file: {exc}. Nothing was saved.") from None
        if path.lower() in seen:
            continue
        seen.add(path.lower())
        files.append({"path": path, "purpose": _text(item.get("purpose"), "file purpose", required=False)})

    tasks = validate_tasks(_list(raw_plan.get("tasks"), "tasks"))
    plan = {"summary": _text(raw_plan.get("summary"), "plan summary", required=False), "files": files,
            "decisions": _str_list(raw_plan.get("decisions"), "decisions"), "purpose": purpose, "pages": pages,
            "data_models": models, "design": _str_list(obj.get("design"), "design"), "tasks": tasks,
            "open_questions": _str_list(obj.get("open_questions"), "open_questions", 10), "source": "model"}
    return requirements, plan


def validate_tasks(raw: list[Any]) -> list[dict]:
    """Tasks must have unique ids, and every dependency must name an EARLIER task, so the order is a valid
    topological order and cycles are impossible."""
    if len(raw) > MAX_TASKS:
        raise GenerationError(f"The model's plan has too many tasks (limit {MAX_TASKS}); nothing was saved.")
    tasks: list[dict] = []
    ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _TASK_ID.match(item["id"]):
            raise GenerationError("The model's plan had a task without a valid id; nothing was saved.")
        if item["id"] in ids:
            raise GenerationError(f"The model's plan repeats task id {item['id']!r}; nothing was saved.")
        deps = _str_list(item.get("depends_on"), "depends_on", 10)
        unknown = [d for d in deps if d not in ids]
        if unknown:
            raise GenerationError(f"Task {item['id']!r} depends on unknown or later task {unknown[0][:20]!r}; "
                                  "nothing was saved.")
        task_files = []
        for p in _str_list(item.get("files"), "task files", 20):
            try:
                task_files.append(validate_path(p))
            except AppFileError as exc:
                raise GenerationError(f"The model's plan named an invalid file: {exc}. Nothing was saved.") from None
        ids.add(item["id"])
        tasks.append({"id": item["id"], "title": _text(item.get("title"), "task title"), "files": task_files,
                      "depends_on": deps})
    return tasks


# ---- demo mode (deterministic; no AI) -------------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def demo_requirements(request: str, *, modification: bool) -> list[dict]:
    """Each sentence of the request becomes one requirement. This is text splitting, not understanding."""
    parts = [" ".join(p.split()).lstrip("-*• ").strip() for p in _SENTENCE.split(request)]
    parts = [p for p in parts if p][: MAX_REQUIREMENTS - 1]
    reqs = [{"id": f"R{i}", "kind": "functional", "category": "feature" if i > 1 or modification else "purpose",
             "text": p[:MAX_TEXT]} for i, p in enumerate(parts, 1)]
    reqs.append({"id": f"R{len(reqs) + 1}", "kind": "assumption", "category": "other",
                 "text": "Demo mode: the fixed template does not implement these requirements."})
    return reqs


def demo_plan(files: list[str], *, modification: bool) -> dict:
    from forge_control.appbuilder import demo

    if modification:
        planned = [{"path": demo.CHANGES_PATH, "purpose": "Record the change request (demo mode does not implement "
                                                          "it)"}]
    else:
        planned = [{"path": p, "purpose": "Fixed demo template file"} for p in files]
    return {"summary": "Use the fixed Next.js demo template (no AI provider configured).", "files": planned,
            "decisions": ["Demo mode: a deterministic template is used instead of AI generation."],
            "purpose": "", "pages": [{"route": "/", "purpose": "Template home page"}], "data_models": [],
            "design": [], "tasks": [{"id": "T1", "title": "Apply the demo template", "files": [p["path"] for p in planned],
                                     "depends_on": []}],
            "open_questions": [], "source": "demo"}
