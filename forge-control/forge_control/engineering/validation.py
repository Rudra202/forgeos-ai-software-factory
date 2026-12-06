"""Validation of a proposal without running repository code.

Results have a status of passed / failed / warning / skipped / blocked and ``executed_code`` is always False:

* ``patch_integrity``: base content hash matches the snapshot, every diff applies to its base and reproduces the
  proposed content exactly;
* ``path_policy``: every path re-checked against the snapshot;
* ``syntax``: parse-only checks where safe (Python ``ast.parse``, JSON, TOML); never import or execute;
* ``test_discovery`` and ``test_plan``: existing tests related to the changed files, and what *would* be run;
  the plan is text for a human or a future sandbox, never executed here;
* ``sandbox`` and ``test_execution``: capability detection. ForgeOS has no validated isolation (the runner is
  ``disabled``; Docker is unvalidated), so both are ``blocked`` and tests are reported as **not run**.
"""

from __future__ import annotations

import ast
import json
import tomllib
from typing import Any

from forge_control.engineering.diffs import PatchApplyError, apply_unified_diff, sha256_text
from forge_control.engineering.paths import PatchPathError, check_change_path
from forge_control.engineering.proposals import ProposalWorkspace
from forge_control.execution.base import ExecutionMode, ExecutionRunner
from forge_control.intelligence.access import BoundedSnapshotAccess
from forge_control.intelligence.analyzers.facts import Facts, is_test_path

MAX_SYNTAX_BYTES = 512 * 1024


def _result(kind: str, status: str, summary: str, **details: Any) -> dict[str, Any]:
    return {"kind": kind, "status": status, "summary": summary[:500], "details": details, "executed_code": False}


def _syntax_error(path: str, text: str) -> tuple[bool, str | None]:
    """(checked, error). Parse only; nothing is imported, compiled to bytecode or executed."""
    if len(text.encode("utf-8")) > MAX_SYNTAX_BYTES:
        return False, None
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    try:
        if ext == "py":
            ast.parse(text, filename=path)
        elif ext == "json":
            json.loads(text)
        elif ext == "toml":
            tomllib.loads(text)
        else:
            return False, None
    except SyntaxError as exc:
        return True, f"line {exc.lineno}: {exc.msg}"
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        return True, str(exc)[:200]
    except (RecursionError, MemoryError):
        return True, "too deeply nested to check"
    return True, None


def sandbox_status(runner: ExecutionRunner) -> tuple[str, str]:
    if runner.mode is ExecutionMode.DISABLED:
        return "blocked", ("Code execution is disabled and no validated sandbox exists (Docker is unavailable or "
                           "unvalidated on this host). Repository code and tests are not run.")
    return "blocked", (f"Execution mode '{runner.mode}' is not a validated isolation boundary in this phase; "
                       "repository code and tests are not run.")


def validate(ws: ProposalWorkspace, access: BoundedSnapshotAccess, facts: Facts, runner: ExecutionRunner) -> list[dict[str, Any]]:
    index = access.index()
    results: list[dict[str, Any]] = []
    if not ws.files:
        results.append(_result("patch_integrity", "failed", "The proposal contains no file changes"))
    else:
        problems = []
        for path, f in sorted(ws.files.items()):
            old = ws.originals.get(path)
            meta = index.files.get(path)
            if f.change_type != "add" and (old is None or meta is None or sha256_text(old) != meta.sha256
                                           or f.base_sha256 != meta.sha256):
                problems.append({"path": path, "problem": "base content does not match the snapshot"})
                continue
            try:
                rebuilt = apply_unified_diff(old, f.diff)
            except PatchApplyError as exc:
                problems.append({"path": path, "problem": str(exc)})
                continue
            expected = f.new_content if f.change_type != "delete" else ""
            if rebuilt != (expected or "") or (f.new_content is not None and sha256_text(f.new_content) != f.new_sha256):
                problems.append({"path": path, "problem": "diff does not reproduce the proposed content"})
        results.append(_result("patch_integrity", "failed" if problems else "passed",
                               f"{len(problems)} file(s) failed integrity checks" if problems
                               else f"All {len(ws.files)} diff(s) apply to their exact base content", problems=problems[:50]))
    dirs = index.directories()
    path_problems = []
    for path, f in sorted(ws.files.items()):
        try:
            check_change_path(path, f.change_type, files=index.files, directories=dirs)
        except PatchPathError as exc:
            path_problems.append({"path": path, "problem": str(exc)})
    results.append(_result("path_policy", "failed" if path_problems else "passed",
                           f"{len(path_problems)} unsafe or invalid path(s)" if path_problems
                           else "All paths are inside the snapshot and allowed", problems=path_problems))
    checked, errors = [], []
    for path, f in sorted(ws.files.items()):
        if f.new_content is None:
            continue
        did, error = _syntax_error(path, f.new_content)
        if did:
            checked.append(path)
            if error:
                errors.append({"path": path, "error": error})
    results.append(_result("syntax", "failed" if errors else "passed" if checked else "skipped",
                           f"{len(errors)} of {len(checked)} file(s) have syntax errors" if errors
                           else f"{len(checked)} file(s) parsed without errors (parse only, nothing executed)" if checked
                           else "No file type with a safe parser (Python, JSON, TOML) was changed",
                           checked=checked, errors=errors))
    changed = set(ws.files)
    related = sorted({src for src, dst, _l in facts.edges if dst in changed and is_test_path(src)} |
                     {p for p in changed if is_test_path(p)})
    results.append(_result("test_discovery", "passed" if related else "warning",
                           f"{len(related)} test file(s) relate to the changed files" if related
                           else "No existing or proposed test relates to the changed files", tests=related[:100]))
    frameworks = {name for name, (area, *_r) in facts.frameworks.items() if area == "testing"}
    plan = []
    for test in related[:50]:
        if test.endswith(".py"):
            plan.append({"test": test, "framework": "pytest" if "pytest" in frameworks else "unittest"})
        elif test.endswith((".ts", ".tsx", ".js", ".jsx")):
            plan.append({"test": test, "framework": next((f for f in ("Vitest", "Jest", "Playwright") if f in frameworks), "unknown")})
        else:
            plan.append({"test": test, "framework": "unknown"})
    results.append(_result("test_plan", "passed" if plan else "warning",
                           f"{len(plan)} test file(s) would be run in a validated sandbox" if plan
                           else "No tests to plan", tests=plan, note="Planned only; nothing was executed."))
    status, reason = sandbox_status(runner)
    results.append(_result("sandbox", status, reason, mode=str(runner.mode)))
    results.append(_result("test_execution", "blocked", "Tests were NOT executed: no validated sandbox is available",
                           mode=str(runner.mode)))
    return results
