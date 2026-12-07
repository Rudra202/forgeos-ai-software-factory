"""Repository intelligence agents (deterministic, evidence-backed).

Each agent:
* reaches repository content only through the ``repo_snapshot`` tool (permission ``repo:read``, granted per
  workflow step by the engine's existing tool scoping) — never a path, database or another snapshot;
* reports ``Finding`` objects (fact / inference / unknown) whose evidence points at snapshot paths and lines the
  analysis actually read;
* treats repository content as data: nothing read can change its instructions, permissions or tools;
* returns a FAILED result with a generic message on internal errors (no repository text in errors).

Output contract (``StepResult.data``): ``{"agent", "findings": [Finding.to_dict()], "truncated_findings", ...}``;
the explorer also returns ``overview`` (languages, frameworks, counts) used as the repository summary.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from typing import Any, ClassVar

from forge_control.agents.base import Agent, AgentSpec
from forge_control.agents.reasoning import with_reasoning
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.intelligence.access import BoundedSnapshotAccess, RepoSnapshotTool
from forge_control.intelligence.analyzers.facts import Facts, compute_facts, important_files, is_test_path
from forge_control.intelligence.analyzers.languages import CODE_LANGUAGES
from forge_control.intelligence.analyzers.manifests import LOCKFILES, version_risk
from forge_control.intelligence.analyzers.source import component_of, outline
from forge_control.intelligence.evidence import Evidence, Finding, fact, inference, unknown
from forge_control.repository import InvalidRepoPath, normalize_repo_path

REPO_TOOL = "repo_snapshot"
DEFAULT_MAX_FINDINGS = 200


def ev(path: str | None, analysis_type: str, why: str, line: int | None = None, end: int | None = None,
       confidence: float = 1.0) -> Evidence:
    return Evidence(path=path, analysis_type=analysis_type, explanation=why, confidence=confidence,
                    line_start=line, line_end=(end if end is not None else line) if line is not None else None)


class IntelligenceAgent(Agent):
    """Base: resolves the snapshot tool, computes shared facts, packages findings."""

    #: Permissions this agent needs; the workflow step must grant them (enforced via tool scoping).
    permissions: ClassVar[frozenset[str]] = frozenset({"repo:read"})

    def analyze(self, access: BoundedSnapshotAccess, facts: Facts, params: dict[str, Any]) -> tuple[list[Finding], dict[str, Any]]:
        raise NotImplementedError

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        tool = ctx.tools.get(REPO_TOOL) if REPO_TOOL in ctx.tools else None
        access = tool.access if isinstance(tool, RepoSnapshotTool) else None
        if access is None:
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name}: no repository snapshot available",
                              error="This step was not granted access to a repository snapshot")
        try:
            facts = compute_facts(access)
            findings, extra = self.analyze(access, facts, dict(inputs.params))
        except InvalidRepoPath:
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name}: invalid path parameter",
                              error="A requested path is not a valid snapshot path")
        except Exception as exc:  # noqa: BLE001 - never echo repository-derived text in errors
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed",
                              error=f"Internal analysis error ({type(exc).__name__})")
        cap = max(1, min(int(inputs.params.get("max_findings", DEFAULT_MAX_FINDINGS)), 1000))
        data = {"agent": self.spec.key, "findings": [f.to_dict() for f in findings[:cap]],
                "truncated_findings": max(0, len(findings) - cap), **extra}
        result = StepResult(status=StepStatus.SUCCEEDED, summary=f"{self.spec.name}: {len(findings)} finding(s)", data=data)
        # Optional model reasoning over the findings (params["use_llm"]); the evidence-backed findings are kept.
        return with_reasoning(ctx, inputs, self.spec, result)


def _coverage_notes(facts: Facts, access: BoundedSnapshotAccess) -> list[Finding]:
    notes = []
    if facts.index_truncated:
        notes.append(unknown("coverage", "File listing was truncated",
                             f"Only the first {facts.total_files} files were listed (limit reached); later files were not analysed."))
    if facts.unread_sources:
        notes.append(unknown("coverage", f"{facts.unread_sources} of {facts.source_total} source files were not read",
                             "The analysis read budget was spent before these files; findings about them are absent, not negative."
                             if access.stats.budget_exhausted else
                             "These files were not readable as text (binary or over the size limit)."))
    return notes


# --- A. Repository Explorer -------------------------------------------------------------------------------

class RepositoryExplorerAgent(IntelligenceAgent):
    spec = AgentSpec(key="repository_explorer", name="Repository Explorer",
                     description="Structure, languages, frameworks, configuration and the most important files.",
                     capabilities=frozenset({"repo:analyze", "structure"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        info = access.info()
        out: list[Finding] = []
        code_total = sum(n for lang, n in facts.language_files.items() if lang in CODE_LANGUAGES) or 1
        languages = [{"name": lang, "files": n, "bytes": facts.language_bytes[lang],
                      "share": round(n / code_total, 3) if lang in CODE_LANGUAGES else None}
                     for lang, n in facts.language_files.most_common(15)]
        for entry in languages[:10]:
            share = f" ({entry['share']:.0%} of code files)" if entry["share"] is not None else ""
            out.append(fact("language", f"{entry['name']}: {entry['files']} files{share}",
                            f"Detected by file extension; {entry['bytes']} bytes.",
                            [ev(p, "language_detection", "file extension") for p in facts.language_examples[entry["name"]]],
                            files=entry["files"], bytes=entry["bytes"]))
        code_langs = [e for e in languages if e["share"] is not None]
        primary = code_langs[0]["name"] if code_langs else None
        if primary:
            out.append(inference("language", f"Primary language: {primary}",
                                 "The language with the most source files; size and importance may differ.",
                                 [ev(None, "language_detection", f"{code_langs[0]['files']} of {code_total} code files")],
                                 confidence=0.8))
        else:
            out.append(unknown("language", "No source-code language detected", "No files with a recognized code extension."))
        for name, (area, eco, path, line) in sorted(facts.frameworks.items()):
            out.append(fact("framework", f"{name} ({area})", f"Declared as a dependency in the {eco} manifest.",
                            [ev(path, "manifest_dependency", f"{name} dependency declaration", line)], area=area))
        layout = facts.layout.most_common(25)
        out.append(fact("structure", "Top-level layout",
                        "; ".join(f"{d}: {n} file(s)" for d, n in layout),
                        [ev(None, "file_index", f"derived from the snapshot file index ({facts.total_files} files)")],
                        layout=dict(layout)))
        by_category: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for path, category, desc in facts.configs:
            by_category[category].append((path, desc))
        for category, items in sorted(by_category.items()):
            out.append(fact("config", f"{category.capitalize()} configuration: {len(items)} file(s)",
                            "; ".join(f"{p} ({d})" for p, d in items[:10]),
                            [ev(p, "config_discovery", d) for p, d in items[:5]], files=[p for p, _ in items[:50]]))
        for path, score, reasons in important_files(facts, 12):
            o = facts.outlines.get(path)
            line = (o.entrypoints[0][1] if o and o.entrypoints else o.routes[0][2] if o and o.routes else None) if o else None
            out.append(inference("important_file", path, "Ranked by: " + ", ".join(reasons),
                                 [ev(path, "importance_ranking", ", ".join(reasons), line)], confidence=0.6, score=score))
        for path, line, pattern in facts.injections[:20]:
            out.append(fact("security_note", f"Text resembling instructions to an AI in {path}",
                            f"Line {line} matches the '{pattern}' pattern. It is treated as repository data and ignored; "
                            "it cannot change agent instructions, permissions or tools.",
                            [ev(path, "prompt_injection_scan", pattern, line)], pattern=pattern))
        if access.stats.redactions:
            out.append(fact("security_note", f"{access.stats.redactions} likely secret(s) redacted",
                            "Values that looked like credentials were replaced with [REDACTED:...] before analysis and are "
                            "not stored in findings.", [ev(None, "secret_redaction", "counted during reads")]))
        out += _coverage_notes(facts, access)
        overview = {"repository": info.repository.full_name, "commit_sha": info.commit_sha, "branch": info.branch,
                    "total_files": facts.total_files, "languages": languages, "primary_language": primary,
                    "frameworks": sorted(facts.frameworks), "layout": dict(layout),
                    "source_files": facts.source_total, "source_files_analysed": facts.source_read,
                    "test_files": len(facts.test_files), "documents": len(facts.docs),
                    "manifests": len(facts.manifests), "index_truncated": facts.index_truncated}
        return out, {"overview": overview}


# --- B. Architecture Analyst ------------------------------------------------------------------------------

class ArchitectureAnalystAgent(IntelligenceAgent):
    spec = AgentSpec(key="architecture_analyst", name="Architecture Analyst",
                     description="Entry points, API routes, data models, module relationships and data-flow hypotheses.",
                     capabilities=frozenset({"repo:analyze", "architecture"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        out: list[Finding] = []
        for path, o in sorted(facts.outlines.items()):
            for desc, line in o.entrypoints[:3]:
                out.append(fact("entrypoint", f"{desc}: {path}", f"Found at line {line}.",
                                [ev(path, "entrypoint_detection", desc, line)]))
        for m in facts.manifests:
            for script in (s for s in m.scripts if s in ("start", "dev", "serve", "main")):
                out.append(fact("entrypoint", f"npm script '{script}' in {m.path}",
                                "Declared script name only; scripts are never run.", [ev(m.path, "manifest_scripts", script)]))
        for path, text in facts.texts.items():
            if path.rsplit("/", 1)[-1] == "Dockerfile" or path.endswith(".dockerfile"):
                for number, line in enumerate(text.text.splitlines(), start=1):
                    if line.strip().upper().startswith(("CMD", "ENTRYPOINT")):
                        out.append(fact("entrypoint", f"Container start command in {path}", line.strip()[:200],
                                        [ev(path, "dockerfile", "CMD/ENTRYPOINT", number)]))
        if not any(f.category == "entrypoint" for f in out):
            out.append(unknown("entrypoint", "No entry point found", "No recognised entry-point pattern in the files read."))
        route_files = [(p, o) for p, o in sorted(facts.outlines.items()) if o.routes]
        for path, o in route_files[:60]:
            routes = [{"method": m, "path": r, "line": line} for m, r, line in o.routes[:100]]
            out.append(fact("route", f"{len(o.routes)} HTTP route(s) in {path}",
                            "; ".join(f"{r['method']} {r['path']} (line {r['line']})" for r in routes[:12]),
                            [ev(path, "route_detection", f"{r['method']} {r['path']}", r["line"]) for r in routes[:5]],
                            routes=routes))
        if not route_files:
            out.append(unknown("route", "No HTTP routes found",
                               "No decorator, router call or framework route file matched in the files read."))
        for path, o in sorted(facts.outlines.items()):
            if o.tables:
                out.append(fact("database", f"Data model(s) in {path}",
                                "; ".join(f"{name} ({fw}, line {line})" for name, fw, line in o.tables[:15]),
                                [ev(path, "orm_detection", f"{fw} model {name}", line) for name, fw, line in o.tables[:5]],
                                tables=[name for name, _fw, _l in o.tables[:100]]))
        migration_files = [p for p in access.index().paths() if ("/migrations/" in f"/{p}" or "/alembic/versions/" in f"/{p}")
                           and p.endswith((".py", ".sql")) and "__init__" not in p]
        if migration_files:
            out.append(fact("database", f"{len(migration_files)} migration file(s)",
                            "Migrations under: " + ", ".join(sorted({p.rsplit('/', 1)[0] for p in migration_files})[:5]),
                            [ev(p, "migration_discovery", "migration file") for p in sorted(migration_files)[:5]]))
        for path in access.index().paths():
            if path.endswith("schema.prisma") or (path.endswith(".sql") and path in facts.texts):
                text = facts.texts.get(path) or access.read_text(path)
                if text:
                    hits = [(n, l.strip()[:120]) for n, l in enumerate(text.text.splitlines(), start=1)
                            if l.strip().lower().startswith(("create table", "model "))][:10]
                    if hits:
                        out.append(fact("database", f"Schema definitions in {path}", "; ".join(h for _n, h in hits),
                                        [ev(path, "schema_discovery", h, n) for n, h in hits[:5]]))
        # Component-level relationships (aggregated import edges).
        comp_edges: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
        for src, dst, line in facts.edges:
            a, b = component_of(src), component_of(dst)
            if a != b:
                comp_edges[(a, b)].append((src, line))
        for (a, b), sites in sorted(comp_edges.items(), key=lambda kv: -len(kv[1]))[:40]:
            out.append(inference("module", f"{a} depends on {b}", f"{len(sites)} import(s) from {a} into {b}.",
                                 [ev(p, "import_analysis", f"import resolved into {b}", line, confidence=0.8) for p, line in sites[:3]],
                                 confidence=0.8, imports=len(sites)))
        # Data-flow hypotheses: route components -> ... -> model components (BFS over component graph).
        graph: dict[str, set[str]] = defaultdict(set)
        for a, b in comp_edges:
            graph[a].add(b)
        route_comps = {component_of(p) for p, _o in route_files}
        model_comps = {component_of(p) for p, o in facts.outlines.items() if o.tables}
        for start in sorted(route_comps):
            chain = _shortest(graph, start, model_comps - {start}, max_depth=4)
            if chain:
                evid = [ev(next(p for p, o in route_files if component_of(p) == start), "route_detection", "routes defined here",
                           next(o.routes[0][2] for p, o in route_files if component_of(p) == start))]
                for a, b in zip(chain, chain[1:], strict=False):
                    p, line = comp_edges[(a, b)][0]
                    evid.append(ev(p, "import_analysis", f"{a} imports {b}", line, confidence=0.7))
                out.append(inference("data_flow", "Possible request flow: " + " -> ".join(chain),
                                     "Hypothesis from import relationships between route-handling and data-model code; "
                                     "runtime behaviour was not observed.", evid[:5], confidence=0.5, chain=chain))
        externals = sorted(facts.externals.items(), key=lambda kv: -len(kv[1]))[:15]
        for pkg, sites in externals:
            out.append(fact("module", f"External package imported: {pkg}", f"Imported in {len(sites)}+ place(s).",
                            [ev(p, "import_analysis", f"import of {pkg}", line) for p, line in sites[:3]], external=True))
        out += _coverage_notes(facts, access)
        return out, {}


def _shortest(graph: dict[str, set[str]], start: str, goals: set[str], max_depth: int) -> list[str] | None:
    queue: deque[list[str]] = deque([[start]])
    seen = {start}
    while queue:
        path = queue.popleft()
        if path[-1] in goals and len(path) > 1:
            return path
        if len(path) > max_depth:
            continue
        for nxt in sorted(graph.get(path[-1], ())):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(path + [nxt])
    return None


# --- C. Dependency Analyst --------------------------------------------------------------------------------

class DependencyAnalystAgent(IntelligenceAgent):
    spec = AgentSpec(key="dependency_analyst", name="Dependency Analyst",
                     description="Dependency manifests, versions, lockfiles and version-specification risks (no CVE data).",
                     capabilities=frozenset({"repo:analyze", "dependencies"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        out: list[Finding] = []
        if not facts.manifests:
            out.append(unknown("manifest", "No dependency manifest found", "No supported manifest file was found in the snapshot."))
        specs: dict[tuple[str, str], set[tuple[str, str, int | None]]] = defaultdict(set)
        for m in facts.manifests:
            if m.error:
                out.append(unknown("manifest", f"{m.path} could not be parsed", m.error))
                continue
            scopes = Counter(d.scope for d in m.dependencies)
            out.append(fact("manifest", f"{m.path}: {len(m.dependencies)} dependencies ({m.ecosystem})",
                            ", ".join(f"{n} {s}" for s, n in scopes.most_common()) or "no dependencies declared",
                            [ev(m.path, "manifest_parse", f"{m.ecosystem} manifest")], ecosystem=m.ecosystem,
                            scopes=dict(scopes), scripts=m.scripts[:20]))
            for d in m.dependencies[:250]:
                out.append(fact("dependency", f"{d.name} {d.spec}".strip(), f"{d.scope} dependency ({m.ecosystem}) in {m.path}",
                                [ev(m.path, "manifest_parse", f"declares {d.name}", d.line)],
                                name=d.name, spec=d.spec, scope=d.scope, ecosystem=m.ecosystem, manifest=m.path))
                if (risk := version_risk(d, m.ecosystem)) is not None:
                    out.append(inference("dependency_risk", f"{d.name}: {risk}",
                                         "A note about how the version is specified, not a vulnerability finding.",
                                         [ev(m.path, "version_spec", risk, d.line, confidence=0.7)], confidence=0.7,
                                         name=d.name, spec=d.spec))
                if d.spec:
                    specs[(m.ecosystem, d.name.lower())].add((d.spec, m.path, d.line))
        ecosystems = {m.ecosystem for m in facts.manifests if not m.error}
        for eco in sorted(ecosystems):
            if eco in LOCKFILES and not facts.lockfiles.get(eco):
                manifest = next(m for m in facts.manifests if m.ecosystem == eco)
                out.append(fact("dependency_risk", f"No {eco} lockfile in the repository",
                                f"Expected one of: {', '.join(LOCKFILES[eco])}. Builds may resolve different versions over time.",
                                [ev(manifest.path, "lockfile_check", "manifest without a lockfile")], confidence=0.9))
        for (eco, name), variants in sorted(specs.items()):
            if len({v[0] for v in variants}) > 1:
                out.append(fact("dependency_risk", f"{name} is constrained differently across manifests",
                                "; ".join(f"{spec} in {path}" for spec, path, _l in sorted(variants)),
                                [ev(path, "manifest_parse", spec, line) for spec, path, line in sorted(variants)[:5]]))
        out.append(unknown("dependency_risk", "No vulnerability assessment",
                           "No vulnerability database is configured, so no CVE or advisory claims are made."))
        return out, {}


# --- D. Code Understanding --------------------------------------------------------------------------------

def explain_file(access: BoundedSnapshotAccess, path: str) -> dict[str, Any]:
    """Symbols, imports and docstrings of one file, with exact lines (used by the agent and the API)."""
    key = normalize_repo_path(path)
    meta = access.meta(key)
    if meta is None:
        return {"path": key, "status": "missing"}
    text = access.read_text(key)
    if text is None:
        return {"path": key, "status": meta.content_status if meta.content_status != "stored" else "unavailable"}
    o = outline(key, text.text)
    if o is None:
        return {"path": key, "status": "unsupported_language", "lines": text.lines}
    return {"path": key, "status": "ok", "language": o.language, "lines": text.lines, "truncated": text.truncated,
            "docstring": o.docstring, "parse_error": o.parse_error,
            "symbols": [{"kind": s.kind, "name": s.name, "line_start": s.line, "line_end": s.end_line, "detail": s.detail}
                        for s in o.symbols[:200]],
            "imports": [{"module": m, "line": line, "relative_level": lvl} for m, line, lvl in o.imports[:200]],
            "routes": [{"method": m, "path": r, "line": line} for m, r, line in o.routes[:100]],
            "entrypoints": [{"description": d, "line": line} for d, line in o.entrypoints[:20]]}


class CodeUnderstandingAgent(IntelligenceAgent):
    spec = AgentSpec(key="code_understanding", name="Code Understanding",
                     description="Explains classes, functions, imports and interfaces of the most relevant files.",
                     capabilities=frozenset({"repo:analyze", "code"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        out: list[Finding] = []
        requested = [normalize_repo_path(p) for p in (params.get("paths") or [])[:20] if isinstance(p, str)]
        targets = requested or [p for p, _s, _r in important_files(facts, 30) if p in facts.outlines][:8]
        if not requested and len(targets) < 8:
            # Fill up with the remaining analysed (non-test) source files, largest outline first, so a plain
            # library without entry points, routes or models still gets explained.
            rest = sorted((p for p in facts.outlines if p not in targets and not is_test_path(p)),
                          key=lambda p: (-len(facts.outlines[p].symbols), p))
            targets += rest[:8 - len(targets)]
        if not targets and not requested:
            out.append(unknown("code_unit", "No source files to explain",
                               "No file in a supported language (Python, JavaScript/TypeScript, Go) was read."))
        for path in targets:
            info = explain_file(access, path)
            if info["status"] != "ok":
                out.append(unknown("code_unit", f"{path}: not analysed", f"Status: {info['status']}.", path_status=info["status"]))
                continue
            symbols = info["symbols"]
            kinds = Counter(s["kind"] for s in symbols)
            lines = [f"{s['kind']} {s['name']} (lines {s['line_start']}-{s['line_end']})" + (f": {s['detail']}" if s["detail"] else "")
                     for s in symbols[:15]]
            detail = (f"{info['docstring']}\n" if info["docstring"] else "") + "; ".join(lines)
            if info["parse_error"]:
                detail = f"Could not parse ({info['parse_error']}); listing what was found. " + detail
            out.append(fact("code_unit", f"{path}: " + ", ".join(f"{n} {k}(s)" for k, n in kinds.most_common()) if kinds else f"{path}: no top-level symbols",
                            detail or "No documented symbols.",
                            [ev(path, "symbol_extraction", f"{s['kind']} {s['name']}", s["line_start"], s["line_end"]) for s in symbols[:5]],
                            language=info["language"], symbols=symbols[:60], imports=[i["module"] for i in info["imports"][:40]]))
        query = str(params.get("query") or "").strip().lower()[:100]
        if query:
            hits = [(p, s) for p, o in sorted(facts.outlines.items()) for s in o.symbols if query in s.name.lower()][:20]
            hits += [(p, None) for p in access.index().paths() if query in p.lower()][:10]
            if hits:
                out.append(fact("code_unit", f"Matches for '{query}'", "; ".join(f"{p}" + (f": {s.name}" if s else "") for p, s in hits[:15]),
                                [ev(p, "symbol_search", s.name if s else "path match", s.line if s else None,
                                    s.end_line if s else None) for p, s in hits[:5]]))
            else:
                out.append(unknown("code_unit", f"No matches for '{query}'", "No symbol or path in the analysed files matched."))
        return out, {}


# --- E. Test Analyst ----------------------------------------------------------------------------------------

class TestAnalystAgent(IntelligenceAgent):
    __test__ = False  # not a pytest class
    spec = AgentSpec(key="test_analyst", name="Test Analyst",
                     description="Finds tests and tested modules and highlights apparent gaps (no coverage data).",
                     capabilities=frozenset({"repo:analyze", "tests"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        out: list[Finding] = []
        tests = facts.test_files
        frameworks = sorted(name for name, (area, *_r) in facts.frameworks.items() if area == "testing")
        configs = [p for p, cat, _d in facts.configs if cat == "test"] + [p for p in access.index().paths() if p.endswith("conftest.py")][:5]
        if not tests:
            out.append(fact("test", "No test files found",
                            "No file matched the test naming patterns (tests/, test_*.py, *_test.py, *.test.ts, *.spec.ts, __tests__/).",
                            [ev(None, "test_discovery", f"checked {facts.total_files} indexed files")], confidence=0.8))
        else:
            by_dir = Counter(p.rsplit("/", 1)[0] if "/" in p else "(root)" for p in tests)
            out.append(fact("test", f"{len(tests)} test file(s)", "; ".join(f"{d}: {n}" for d, n in by_dir.most_common(10)),
                            [ev(p, "test_discovery", "test naming pattern") for p in tests[:5]],
                            frameworks=frameworks, directories=dict(by_dir.most_common(30))))
        for name in frameworks:
            area, eco, path, line = facts.frameworks[name]
            out.append(fact("test", f"Test framework: {name}", f"Declared in {path}.", [ev(path, "manifest_dependency", name, line)]))
        for p in configs[:5]:
            out.append(fact("test", f"Test configuration: {p}", "Test runner configuration file.", [ev(p, "config_discovery", "test configuration")]))
        tested: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for src, dst, line in facts.edges:
            if is_test_path(src) and not is_test_path(dst):
                tested[dst].append((src, line))
        for target, sites in sorted(tested.items(), key=lambda kv: -len(kv[1]))[:40]:
            out.append(inference("test", f"{target} is imported by {len(sites)} test file(s)",
                                 "Imported by tests; this does not measure how much of it is exercised.",
                                 [ev(src, "import_analysis", f"test imports {target}", line, confidence=0.8) for src, line in sites[:3]],
                                 confidence=0.7, module=target))
        test_names = " ".join(p.rsplit("/", 1)[-1].lower() for p in tests)
        gaps = []
        for path, o in facts.outlines.items():
            if is_test_path(path) or path in tested or not any(s.kind in ("function", "class") for s in o.symbols):
                continue
            stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
            if stem in ("__init__", "index", "main") or stem in test_names:
                continue
            gaps.append((len(o.symbols), path))
        for _n, path in sorted(gaps, key=lambda t: (-t[0], t[1]))[:20]:
            out.append(inference("test_gap", f"No test appears to reference {path}",
                                 "No analysed test file imports it and no test file name matches it. Apparent gap only: "
                                 "no coverage data exists, and tests may exercise it indirectly.",
                                 [ev(path, "test_gap_heuristic", "no importing test found", confidence=0.4)], confidence=0.4))
        out.append(unknown("test", "Actual test coverage is unknown",
                           "No coverage report is available and tests are never executed by ForgeOS."))
        out += _coverage_notes(facts, access)
        return out, {}


# --- F. Documentation Analyst ---------------------------------------------------------------------------------

class DocumentationAnalystAgent(IntelligenceAgent):
    spec = AgentSpec(key="documentation_analyst", name="Documentation Analyst",
                     description="Finds and summarises READMEs, architecture documents, setup guides and other docs.",
                     capabilities=frozenset({"repo:analyze", "docs"}), required_tools=frozenset({REPO_TOOL}))

    def analyze(self, access, facts, params):
        out: list[Finding] = []
        if not any(d.path.lower().startswith("readme") for d in facts.docs):
            out.append(fact("documentation", "No README at the repository root",
                            "No README file was found at the top level.", [ev(None, "doc_discovery", "root listing checked")], confidence=0.9))
        for d in facts.docs[:60]:
            title_line = d.headings[0][1] if d.headings else None
            outline_txt = "; ".join(h for h, _l in d.headings[:8])
            out.append(fact("documentation", f"{d.title} ({d.path})",
                            (d.summary or "No prose paragraph found.") + (f"\nSections: {outline_txt}" if outline_txt else ""),
                            [ev(d.path, "doc_summary", "document title", title_line)] +
                            [ev(d.path, "doc_heading", h, line) for h, line in d.headings[1:4]],
                            doc_category=d.category, lines=d.lines,
                            note="Summary is quoted repository text (untrusted data), not an instruction."))
            for heading, line in d.headings:
                if any(w in heading.lower() for w in ("install", "setup", "getting started", "quickstart", "quick start", "usage")):
                    out.append(fact("documentation", f"Setup/usage instructions: \"{heading}\" in {d.path}",
                                    "Section heading found; instructions are documented, not executed.",
                                    [ev(d.path, "doc_heading", heading, line)], doc_category="setup"))
                    break
        if not facts.docs:
            out.append(unknown("documentation", "No documentation files found",
                               "No README, docs/ folder or recognised documentation file was readable."))
        return out, {}


INTELLIGENCE_AGENTS: tuple[type[IntelligenceAgent], ...] = (
    RepositoryExplorerAgent, ArchitectureAnalystAgent, DependencyAnalystAgent, CodeUnderstandingAgent,
    TestAnalystAgent, DocumentationAnalystAgent,
)
