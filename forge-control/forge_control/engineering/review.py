"""Code review of a proposed change set (deterministic, evidence-backed).

Every finding has a severity (critical/high/medium/low/info), a status and evidence:

* ``confirmed``: a fact about the proposal (a credential is added, a file outside the plan is changed, a
  requirement has no change, no test changes);
* ``potential``: a pattern that often indicates a problem and needs a human look (shell execution, SQL built from
  strings, removed authorization checks, ...).

Evidence points at the proposal: the path plus the line range on the new side (added lines) or the old side
(removed lines), taken from the diff itself. Explanations are secret-redacted. No vulnerability database is
consulted, so no CVE claims are made.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from forge_control.engineering.diffs import DiffLine, iter_diff_lines
from forge_control.engineering.proposals import ProposalWorkspace
from forge_control.intelligence.analyzers.facts import is_test_path
from forge_control.intelligence.analyzers.manifests import parse_manifest, version_risk
from forge_control.intelligence.redaction import redact

SEVERITIES = ("critical", "high", "medium", "low", "info")
MAX_FINDINGS = 150
_SECURITY_PATH = re.compile(r"(auth|login|session|password|permission|tenan|security|csrf|crypt|token|secret|acl|"
                            r"rbac|oauth|credential|middleware)", re.I)

# (category, severity, title, pattern) applied to added lines.
_ADDED_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    ("security", "high", "Dynamic code execution", re.compile(r"(?<![\w.])(eval|exec)\s*\(|new\s+Function\s*\(")),
    ("security", "high", "Shell command execution",
     re.compile(r"shell\s*=\s*True|os\.system\s*\(|os\.popen\s*\(|child_process|\bexecSync\s*\(|\bspawnSync\s*\(")),
    ("security", "high", "Unsafe deserialization",
     re.compile(r"pickle\.loads?\s*\(|marshal\.loads?\s*\(|yaml\.load\s*\((?![^)]*SafeLoader)|yaml\.unsafe_load")),
    ("security", "high", "SQL assembled from strings",
     re.compile(r"(?i)(execute|text|raw|query)\s*\(\s*f[\"'][^\"']*\b(select|insert|update|delete)\b|"
                r"[\"']\s*\b(select|insert|update|delete)\b[^\"']*[\"']\s*(\+|%\s)|\b(select|insert|update|delete)\b[^\"'\n]*[\"']\s*\.format\(")),
    ("security", "high", "TLS verification disabled",
     re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED|InsecureSkipVerify:\s*true")),
    ("security", "medium", "Raw HTML rendering", re.compile(r"dangerouslySetInnerHTML|\.innerHTML\s*=|\bv-html\b|\|\s*safe\b")),
    ("security", "medium", "Wildcard CORS",
     re.compile(r"allow_origins\s*=\s*\[\s*[\"']\*|Access-Control-Allow-Origin[\"']?\s*[:,]\s*[\"']\*|origin\s*:\s*[\"']\*")),
    ("security", "medium", "Weak hash algorithm", re.compile(r"hashlib\.(md5|sha1)\s*\(|createHash\(\s*[\"'](md5|sha1)")),
    ("security", "low", "Debug mode enabled", re.compile(r"\bDEBUG\s*=\s*True\b")),
    ("security", "high", "CSRF protection disabled", re.compile(r"csrf_exempt|csrf\s*=\s*False|WTF_CSRF_ENABLED\s*=\s*False")),
    ("data_exposure", "high", "Sensitive value written to logs",
     re.compile(r"(?i)(log(ger)?\.\w+|logging\.\w+|print|console\.(log|info|warn|error|debug))\s*\([^\n]*"
                r"(password|passwd|secret|token|api_?key|credential|authorization)")),
    ("data_exposure", "medium", "Password hash may be exposed", re.compile(r"(?i)(password_hash|hashed_password)")),
    ("error_handling", "medium", "Bare except", re.compile(r"^\s*except\s*:\s*(#.*)?$")),
    ("error_handling", "medium", "Error swallowed", re.compile(r"catch\s*\(\s*\w*\s*\)\s*\{\s*\}|except\s+\w+(\s+as\s+\w+)?\s*:\s*pass\b")),
    ("performance", "medium", "HTTP call without a timeout",
     re.compile(r"requests\.(get|post|put|patch|delete|request)\s*\((?![^)]*timeout)")),
    ("performance", "low", "Blocking sleep", re.compile(r"\btime\.sleep\s*\(")),
    ("maintainability", "info", "TODO/FIXME added", re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")),
)
# Removed lines that look like access control.
_AUTHZ_REMOVED = re.compile(r"require_role|requires?_permission|login_required|permission|authori[sz]|Depends\s*\(|"
                            r"is_member|membership|Forbidden|NotFound|ROLE_RANK|has_access|check_access", re.I)
_TENANT = re.compile(r"workspace_id|tenant|membership|WorkspaceMember|project_id|owner_id|org_id", re.I)


def _ranges(lines: list[DiffLine], side: str) -> tuple[int | None, int | None]:
    nums = [(d.new_no if side == "new" else d.old_no) for d in lines]
    nums = [n for n in nums if n is not None]
    return (min(nums), max(nums)) if nums else (None, None)


class _Findings:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self._seen: set[tuple[Any, ...]] = set()

    def add(self, category: str, severity: str, status: str, title: str, detail: str, path: str | None = None,
            lines: Iterable[DiffLine] = (), side: str = "new", explanation: str = "") -> None:
        lines = list(lines)
        start, end = _ranges(lines, side) if lines else (None, None)
        key = (category, title, path, start)
        if key in self._seen or len(self.items) >= MAX_FINDINGS:
            return
        self._seen.add(key)
        self.items.append({
            "category": category, "severity": severity, "status": status, "title": title[:300],
            "detail": redact(detail).text[:600], "path": path, "line_start": start, "line_end": end,
            "side": side if start is not None else None,
            "evidence": redact(explanation or (lines[0].text.strip() if lines else "")).text[:300],
        })


def review(ws: ProposalWorkspace, plan: dict[str, Any], understanding: dict[str, Any]) -> list[dict[str, Any]]:
    out = _Findings()
    planned = {c["path"]: c for c in plan.get("file_changes", [])}
    if ws.simulated:
        out.add("maintainability", "info", "confirmed", "Simulated proposal",
                "Generated by the placeholder or the mock provider: it is not a real implementation." if ws.generator != "manual"
                else "Contains simulated content.")
    covered = {k for f in ws.files.values() for k in f.requirement_keys}
    for req in understanding.get("functional", []):
        if req["key"] not in covered:
            out.add("requirement_alignment", "high", "confirmed", f"{req['key']} is not addressed by any change",
                    req["text"])
    source_changed = False
    tests_changed = False
    for path, f in sorted(ws.files.items()):
        lines = list(iter_diff_lines(f.diff))
        added = [d for d in lines if d.tag == "+"]
        removed = [d for d in lines if d.tag == "-"]
        if is_test_path(path):
            tests_changed = True
        elif f.change_type != "delete" and not path.lower().endswith((".md", ".rst", ".txt")):
            source_changed = True
        if path not in planned:
            out.add("unintended_modification", "high", "confirmed", f"{path} is changed but not in the plan",
                    "Changes outside the reviewed plan need a new plan version or an explicit reason.", path, added[:1] or removed[:1],
                    "new" if added else "old")
        elif planned[path]["change_type"] != f.change_type:
            out.add("unintended_modification", "medium", "confirmed", f"{path}: {f.change_type} instead of the planned "
                    f"{planned[path]['change_type']}", "The kind of change differs from the plan.", path)
        if f.change_type == "delete":
            out.add("unintended_modification", "medium", "potential", f"{path} is deleted", "Confirm the deletion is intended.",
                    path, removed[:1], "old")
        if not f.requirement_keys:
            out.add("requirement_alignment", "medium", "potential", f"{path} is not linked to a requirement",
                    "Every change should trace to a requirement.", path)
        if path.rsplit("/", 1)[-1] in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "uv.lock",
                                       "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock"):
            out.add("dependency_risk", "medium", "potential", f"Lockfile {path} edited by hand",
                    "Lockfiles should be regenerated by the package manager, which ForgeOS never runs.", path)
        for d in added:
            if redact(d.text).count:
                out.add("security", "critical", "confirmed", "Credential added in a change",
                        f"A value that looks like a secret is added to {path}. Use configuration or a secret manager.",
                        path, [d], "new", "credential-like value (redacted)")
            for category, severity, title, pattern in _ADDED_RULES:
                if pattern.search(d.text):
                    if category == "performance" and title == "Blocking sleep" and is_test_path(path):
                        continue
                    out.add(category, severity, "potential", title, f"Added in {path}.", path, [d], "new")
        for d in removed:
            if _AUTHZ_REMOVED.search(d.text):
                category = "tenant_isolation" if _TENANT.search(d.text) else "authorization"
                out.add(category, "high", "potential", "Access-control code removed",
                        f"A removed line in {path} looks like an authorization or tenant check.", path, [d], "old")
            elif _TENANT.search(d.text):
                out.add("tenant_isolation", "medium", "potential", "Tenant scoping changed",
                        f"A removed line in {path} references workspace/tenant scoping.", path, [d], "old")
        if _SECURITY_PATH.search(path) and (added or removed):
            out.add("authorization", "medium", "potential", f"Security-sensitive file changed: {path}",
                    "Authentication, authorization, session or tenancy code needs a security-focused human review.", path,
                    added[:1] or removed[:1], "new" if added else "old")
        for i, d in enumerate(added):
            if re.match(r"\s*(for|while)\b|.*\.(forEach|map)\(", d.text):
                window = added[i + 1:i + 4]
                q = [w for w in window if re.search(r"\b(execute|session\.get|\.query\(|fetch\(|await db\.|\.objects\.)", w.text)]
                if q:
                    out.add("performance", "low", "potential", "Query or request inside a loop",
                            f"Possible N+1 pattern in {path}.", path, [d, q[0]], "new")
        if f.additions > 400:
            out.add("maintainability", "low", "potential", f"Large change to {path}", f"{f.additions} added lines.", path)
        name = path.rsplit("/", 1)[-1]
        if name in ("package.json", "pyproject.toml", "go.mod", "Cargo.toml", "Gemfile", "composer.json") or \
                name.startswith("requirements") and name.endswith(".txt"):
            before = {d.name: d for d in parse_manifest(path, ws.originals.get(path) or "").dependencies} \
                if ws.originals.get(path) else {}
            after_m = parse_manifest(path, f.new_content or "") if f.new_content else None
            for dep in (after_m.dependencies if after_m else []):
                if dep.name not in before or before[dep.name].spec != dep.spec:
                    hit = next((d for d in added if dep.name in d.text), None)
                    verb = "New" if dep.name not in before else "Changed"
                    out.add("dependency_risk", "medium", "confirmed", f"{verb} dependency: {dep.name} {dep.spec}".strip(),
                            "Review the package and its licence. No vulnerability database is consulted.", path,
                            [hit] if hit else [], "new")
                    note = version_risk(dep, after_m.ecosystem)
                    if note:
                        out.add("dependency_risk", "high" if "VCS" in note else "medium", "potential",
                                f"{dep.name}: {note}", "Version specification risk.", path, [hit] if hit else [], "new")
    if source_changed and not tests_changed:
        out.add("missing_tests", "medium", "confirmed", "No test changes",
                "Source files change but no test file is added or modified.")
    for path in planned:
        if path not in ws.files:
            out.add("requirement_alignment", "low", "confirmed", f"Planned file {path} is not changed",
                    "The proposal omits a file the plan expected to change.", path)
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    out.items.sort(key=lambda f: (rank[f["severity"]], 0 if f["status"] == "confirmed" else 1, f["path"] or ""))
    return out.items
