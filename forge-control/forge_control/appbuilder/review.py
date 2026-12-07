"""Parsing of the model's code review, with evidence checks.

A model review finding is kept only when its evidence can be checked against the inputs:

* a finding about a file must name a file that exists, and its ``evidence`` must be an excerpt that really occurs
  in that file (compared with whitespace normalised);
* a finding about missing functionality (``path`` null) must quote, as ``evidence``, the text of one of the
  analysed requirements.

Anything else is discarded and counted, never stored. Kept findings carry ``verified=True``. Only error-severity
findings trigger an improve round.
"""

from __future__ import annotations

from typing import Any

from forge_control.appbuilder.files import AppFile
from forge_control.appbuilder.generation import GenerationError
from forge_control.appbuilder.planning import load_json_object
from forge_control.intelligence.redaction import redact

MAX_REVIEW_FINDINGS = 30
#: Shorter excerpts (e.g. "x") would match almost any file and prove nothing.
MIN_EVIDENCE_CHARS = 8
SEVERITIES = ("error", "warning", "info")


def _norm(text: str) -> str:
    return " ".join(text.split()).lower()


def parse_review(text: str, files: list[AppFile], requirements: list[dict]) -> tuple[list[dict], int]:
    """Return (verified findings, number discarded). Raises ``GenerationError`` for malformed output."""
    obj = load_json_object(text, "review")
    raw = obj.get("findings")
    if not isinstance(raw, list):
        raise GenerationError("The model's review had no 'findings' list.")
    contents = {f.path: _norm(f.content) for f in files}
    reqs = {_norm(r["text"]): r["id"] for r in requirements}
    kept: list[dict] = []
    discarded = 0
    for item in raw[:100]:
        finding = _verify(item, contents, reqs)
        if finding is None or len(kept) >= MAX_REVIEW_FINDINGS:
            discarded += 1
            continue
        finding["id"] = f"V{len(kept) + 1}"
        kept.append(finding)
    return kept, discarded


def _verify(item: Any, contents: dict[str, str], reqs: dict[str, str]) -> dict | None:
    if not isinstance(item, dict):
        return None
    severity, message, evidence = item.get("severity"), item.get("message"), item.get("evidence")
    path, category = item.get("path"), item.get("category")
    if severity not in SEVERITIES or not isinstance(message, str) or not message.strip():
        return None
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 400:
        return None
    if path is not None and not isinstance(path, str):
        return None
    ev = _norm(evidence)
    requirement = None
    if path is None:
        requirement = reqs.get(ev)
        if requirement is None:
            return None
    elif path not in contents or len(ev) < MIN_EVIDENCE_CHARS or ev not in contents[path]:
        return None
    category = category if isinstance(category, str) and category.isidentifier() else "review"
    return {"id": "", "severity": severity, "path": path, "message": redact(" ".join(message.split())).text[:300],
            "source": "review", "category": category[:40], "line": None,
            "evidence": redact(" ".join(evidence.split())).text[:200], "verified": True,
            **({"requirement": requirement} if requirement else {})}
