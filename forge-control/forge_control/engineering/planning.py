"""Requirement decomposition, repository context, the implementation plan and its review (deterministic).

* Units: one per explicit functional requirement, targeting the relevant files that match *that* requirement's
  terms (falling back to the task's best matches, labelled as such), ordered data -> services -> API -> UI, with
  dependencies taken from the import graph (with the importing line as evidence).
* File changes: every planned path passes ``check_change_path`` against the snapshot; anything else is listed in
  ``rejected_paths``. A file is only reported ``inspected`` when its content was actually read.
* New test files are proposed only inside a test directory that already exists.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from forge_control.engineering.paths import PatchPathError, check_change_path
from forge_control.engineering.understanding import _DATA_PATH, _SECURITY_PATH, _terms
from forge_control.intelligence.access import BoundedSnapshotAccess
from forge_control.intelligence.analyzers.facts import Facts, is_test_path

MAX_UNITS = 20
MAX_FILES_PER_UNIT = 5
MAX_FILE_CHANGES = 30
LAYERS = ("data", "service", "api", "ui", "other", "tests", "docs")
_LAYER_PATTERNS = (
    ("data", _DATA_PATH),
    ("api", re.compile(r"(^|/)(routes?|api|controllers?|handlers?|views?|endpoints?|server)(/|\.|_|$)", re.I)),
    ("ui", re.compile(r"(^|/)(components?|pages?|ui|frontend|web|app/\(|features?)(/|$)|\.(tsx|jsx|vue|svelte|css|scss|html)$",
                      re.I)),
    ("service", re.compile(r"(^|/)(services?|lib|core|utils?|domain|engine|logic|helpers?)(/|\.|_|$)", re.I)),
)


def layer_of(path: str) -> str:
    if is_test_path(path):
        return "tests"
    if path.lower().endswith((".md", ".rst", ".txt")):
        return "docs"
    for name, pattern in _LAYER_PATTERNS:
        if pattern.search(path):
            return name
    return "other"


def _test_dirs(facts: Facts) -> list[str]:
    dirs = sorted({p.rsplit("/", 1)[0] for p in facts.test_files if "/" in p}, key=lambda d: (d.count("/"), d))
    return dirs[:5]


def _new_test_path(target: str, facts: Facts, existing: set[str]) -> str | None:
    """A conventional test path for ``target`` inside an existing test directory, or None."""
    stem = target.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    ext = target.rsplit(".", 1)[-1] if "." in target else ""
    if stem in ("__init__", "__main__", "index", "main", "conftest", "setup"):
        return None  # package initialisers and entry stubs: tests belong with the modules they expose
    for directory in _test_dirs(facts):
        if ext == "py":
            candidate = f"{directory}/test_{stem}.py"
        elif ext in ("ts", "tsx", "js", "jsx"):
            candidate = f"{directory}/{stem}.test.{'ts' if ext in ('ts', 'tsx') else 'js'}"
        else:
            continue
        if candidate not in existing:
            return candidate
    return None


def decompose(understanding: dict[str, Any], facts: Facts) -> dict[str, Any]:
    relevant = [f for f in understanding.get("relevant_files", []) if not f.get("is_doc")]
    source_relevant = [f for f in relevant if not f.get("is_test")]
    tested_by: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for src, dst, line in facts.edges:
        if is_test_path(src) and not is_test_path(dst):
            tested_by[dst].append((src, line))
    acceptance = understanding.get("acceptance", [])
    constraints = [c["text"] for c in understanding.get("constraints", [])][:10]
    nonfunctional = [n["text"] for n in understanding.get("non_functional", [])][:10]
    units: list[dict[str, Any]] = []
    for req in understanding.get("functional", [])[:MAX_UNITS]:
        req_terms = set(_terms(req["text"]))
        scored = []
        for f in source_relevant:
            reasons = " ".join(f.get("reasons", [])).lower()
            overlap = sum(1 for t in req_terms if t in reasons or t in f["path"].lower())
            if overlap:
                scored.append((overlap, f["score"], f["path"]))
        targets = [p for _o, _s, p in sorted(scored, key=lambda t: (-t[0], -t[1], t[2]))[:MAX_FILES_PER_UNIT]]
        fallback = False
        if not targets:
            targets = [f["path"] for f in source_relevant[:3]]
            fallback = bool(targets)
        meta = {f["path"]: f for f in relevant}
        sensitive = any(meta.get(p, {}).get("security_sensitive") for p in targets)
        data_layer = any(meta.get(p, {}).get("data_layer") for p in targets)
        symbols = sum(len(facts.outlines[p].symbols) for p in targets if p in facts.outlines)
        score = len(targets) + symbols / 25 + (2 if sensitive else 0) + (2 if data_layer else 0)
        tests = []
        for p in targets:
            for src, _line in tested_by.get(p, [])[:3]:
                tests.append({"path": src, "action": "update", "covers": p})
            if not tested_by.get(p):
                tests.append({"path": None, "action": "add", "covers": p})
        risks = []
        if sensitive:
            risks.append("Security-sensitive code: needs a security-focused review")
        if data_layer:
            risks.append("Data model change: needs an additive migration")
        if fallback:
            risks.append("No file matched this requirement's own terms; targets are the task's best matches (inferred)")
        if not targets:
            risks.append("No target file found in the snapshot")
        fan_in = defaultdict(int)
        for _src, dst, _l in facts.edges:
            fan_in[dst] += 1
        for p in targets:
            if fan_in.get(p, 0) >= 5:
                risks.append(f"{p} is imported by {fan_in[p]} files; changes ripple")
        criteria = [a["text"] for a in acceptance if a.get("source", {}).get("derived_from") == req["key"]
                    or a.get("origin") == "explicit"][:8]
        units.append({
            "key": "", "title": req["text"][:200], "requirement_keys": [req["key"]], "files": targets,
            "targets_inferred": fallback, "layer": min((layer_of(p) for p in targets), key=LAYERS.index, default="other"),
            "complexity": "low" if score < 3 else "medium" if score < 6 else "high", "risks": risks, "tests": tests,
            "completion_criteria": criteria + ["Existing tests keep passing (inferred)"],
            "constraints": constraints, "non_functional": nonfunctional, "depends_on": [], "dependency_evidence": [],
        })
    units.sort(key=lambda u: LAYERS.index(u["layer"]))
    for n, unit in enumerate(units, start=1):
        unit["key"] = f"U{n}"
    files_of = {u["key"]: set(u["files"]) for u in units}
    for i, unit in enumerate(units):
        for earlier in units[:i]:
            for src, dst, line in facts.edges:
                if src in files_of[unit["key"]] and dst in files_of[earlier["key"]] and src != dst:
                    if earlier["key"] not in unit["depends_on"]:
                        unit["depends_on"].append(earlier["key"])
                    if len(unit["dependency_evidence"]) < 5:
                        unit["dependency_evidence"].append({"path": src, "line_start": line, "line_end": line,
                                                            "analysis_type": "import_graph",
                                                            "explanation": f"{src} imports {dst}"})
    return {"units": units, "unmatched_requirements": [u["requirement_keys"][0] for u in units if not u["files"]]}


def gather_context(units: list[dict[str, Any]], facts: Facts, access: BoundedSnapshotAccess) -> dict[str, Any]:
    """What is known about each target file: whether it was read, its symbols and the tests that import it."""
    paths = sorted({p for u in units for p in u["files"]})
    tested_by: dict[str, list[str]] = defaultdict(list)
    for src, dst, _l in facts.edges:
        if is_test_path(src) and src not in tested_by[dst]:
            tested_by[dst].append(src)
    files: dict[str, Any] = {}
    for path in paths[:MAX_FILE_CHANGES]:
        text = access.read_text(path)
        outline = facts.outlines.get(path)
        files[path] = {
            "inspected": text is not None, "lines": text.lines if text else None,
            "truncated": bool(text and text.truncated), "language": outline.language if outline else None,
            "symbols": [{"kind": s.kind, "name": s.name, "line_start": s.line, "line_end": s.end_line}
                        for s in (outline.symbols[:40] if outline else [])],
            "tests": tested_by.get(path, [])[:10],
        }
    return {"files": files, "test_directories": _test_dirs(facts)}


def implementation_plan(understanding: dict[str, Any], decomposition: dict[str, Any], context: dict[str, Any],
                        facts: Facts, access: BoundedSnapshotAccess) -> dict[str, Any]:
    index = access.index()
    directories = index.directories()
    relevant = {f["path"]: f for f in understanding.get("relevant_files", [])}
    read_paths = set(access.stats.read_paths)
    req_text = {i["key"]: i["text"] for i in understanding.get("functional", [])}
    changes: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, str]] = []

    def plan_change(path: str, change_type: str, unit: dict[str, Any], reason: str, expected: str,
                    evidence: list[dict[str, Any]], tests: list[str]) -> None:
        try:
            key = check_change_path(path, change_type, files=index.files, directories=directories)
        except PatchPathError as exc:
            rejected.append({"path": path, "reason": str(exc)})
            return
        if key in changes:
            entry = changes[key]
            for field_name, values in (("requirement_keys", unit["requirement_keys"]), ("unit_keys", [unit["key"]])):
                entry[field_name] += [v for v in values if v not in entry[field_name]]
            return
        if len(changes) >= MAX_FILE_CHANGES:
            rejected.append({"path": key, "reason": f"Plan limit of {MAX_FILE_CHANGES} files reached"})
            return
        ctx = context["files"].get(key, {})
        risks = list(unit["risks"])
        if relevant.get(key, {}).get("security_sensitive"):
            risks.append("Security-sensitive file")
        changes[key] = {"path": key, "change_type": change_type, "reason": reason[:500], "expected_change": expected[:500],
                        "requirement_keys": list(unit["requirement_keys"]), "unit_keys": [unit["key"]],
                        "depends_on": list(unit["depends_on"]), "risks": risks[:8], "expected_tests": tests[:8],
                        "evidence": evidence[:5],
                        "inspected": change_type != "add" and (bool(ctx.get("inspected")) or key in read_paths),
                        "layer": layer_of(key)}

    for unit in decomposition["units"]:
        reqs = "; ".join(f"{k}: {req_text.get(k, '')[:120]}" for k in unit["requirement_keys"])
        for path in unit["files"]:
            ctx = context["files"].get(path, {})
            rel = relevant.get(path, {})
            matched = [r for r in rel.get("reasons", []) if r.startswith(("function", "class", "method", "route"))]
            expected = (f"Adjust {', '.join(m.split(' matches')[0] for m in matched[:3])}" if matched
                        else "Add or adjust code") + f" in {path} to satisfy {', '.join(unit['requirement_keys'])}"
            evidence = [e for e in rel.get("evidence", []) if e.get("line_start") is None or ctx.get("inspected")]
            plan_change(path, "modify", unit, f"Implements {reqs}" + (" (target inferred)" if unit["targets_inferred"] else ""),
                        expected, evidence, ctx.get("tests", []))
        for test in unit["tests"]:
            if test["action"] == "update" and test["path"]:
                plan_change(test["path"], "modify", unit, f"Extend tests covering {test['covers']} for {reqs}",
                            f"Add test cases for {', '.join(unit['requirement_keys'])}",
                            [{"path": test["path"], "line_start": None, "line_end": None, "analysis_type": "import_graph",
                              "explanation": f"imports {test['covers']}"}], [test["path"]])
            elif test["action"] == "add":
                new_path = _new_test_path(test["covers"], facts, set(index.files) | set(changes))
                if new_path:
                    plan_change(new_path, "add", unit, f"New tests for {test['covers']} ({reqs})",
                                f"Create tests for {', '.join(unit['requirement_keys'])}", [], [new_path])
    test_requirements = []
    for unit in decomposition["units"]:
        for test in unit["tests"]:
            test_requirements.append({"unit": unit["key"], "covers": test["covers"], "action": test["action"],
                                      "path": test["path"]})
    return {"file_changes": list(changes.values()), "rejected_paths": rejected[:50],
            "test_requirements": test_requirements[:60]}


def review_plan(understanding: dict[str, Any], decomposition: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def add(severity: str, status: str, title: str, detail: str, ref: str | None = None) -> None:
        findings.append({"severity": severity, "status": status, "title": title, "detail": detail, "ref": ref})

    covered = {k for c in plan["file_changes"] for k in c["requirement_keys"]}
    for req in understanding.get("functional", []):
        if req["key"] not in covered:
            add("high", "confirmed", f"{req['key']} has no planned file change", req["text"][:300], req["key"])
    if not understanding.get("functional"):
        add("high", "confirmed", "No explicit functional requirement", "The plan is a skeleton until the request states what "
            "must change.")
    if not plan["file_changes"]:
        add("high", "confirmed", "No file changes planned", "No repository file matched the request.")
    for unit in decomposition["units"]:
        if unit["files"] and not any(t["action"] == "update" or t["path"] for t in unit["tests"]) and \
                not any(c["change_type"] == "add" and unit["key"] in c["unit_keys"] for c in plan["file_changes"]):
            add("medium", "potential", f"{unit['key']} has no test target", "No test imports its files and no test directory "
                "exists for a new test.", unit["key"])
        if unit["targets_inferred"]:
            add("medium", "potential", f"{unit['key']} targets are inferred", "No file matched the requirement's own terms.",
                unit["key"])
        if unit["complexity"] == "high":
            add("low", "potential", f"{unit['key']} is complex", "Consider splitting it.", unit["key"])
    questions = understanding.get("questions", [])
    if questions:
        add("medium", "potential", f"{len(questions)} unresolved question(s)", "; ".join(q["text"][:120] for q in questions[:3]))
    sensitive = [c["path"] for c in plan["file_changes"] if "Security-sensitive file" in c["risks"]]
    if sensitive:
        add("high", "potential", "Security-sensitive files in scope", ", ".join(sensitive[:5]))
    not_inspected = [c["path"] for c in plan["file_changes"] if c["change_type"] == "modify" and not c["inspected"]]
    if not_inspected:
        add("low", "potential", "Some planned files were not read", "Read budget or size limits: " + ", ".join(not_inspected[:5]))
    for r in plan["rejected_paths"][:10]:
        add("medium", "confirmed", f"Path rejected: {r['path'][:120]}", r["reason"])
    return findings
