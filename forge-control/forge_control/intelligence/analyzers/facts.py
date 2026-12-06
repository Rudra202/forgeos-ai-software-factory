"""One bounded static-analysis pass over a snapshot, shared by all intelligence agents.

``compute_facts(access)`` lists the snapshot (paged), then reads files in priority order until the access budget
is spent: manifests, configuration, documentation, entry-point and route candidates, then remaining source
files (shallowest first). Everything is cached on the access object, so the six agents reuse one pass. What was
*not* read is recorded (``coverage``) so findings can say so instead of guessing.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from forge_control.intelligence.access import BoundedSnapshotAccess, TextFile
from forge_control.intelligence.analyzers.languages import config_files, language_stats, top_level_layout
from forge_control.intelligence.analyzers.manifests import LOCKFILES, Manifest, manifest_ecosystem, parse_manifest
from forge_control.intelligence.analyzers.source import (
    JS_EXT,
    PY_EXT,
    Outline,
    component_of,
    external_js,
    external_python,
    outline,
    python_module_map,
    resolve_js,
    resolve_python,
)
from forge_control.intelligence.safety import find_injection_lines

SOURCE_EXT = PY_EXT + JS_EXT + (".go",)
DOC_EXT = (".md", ".rst", ".txt", ".adoc")
ROUTE_HINT = re.compile(r"(route|router|api|view|controller|endpoint|handler|urls|server|app|main)", re.I)
ENTRY_NAMES = {"main.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "__main__.py", "server.py", "index.js",
               "index.ts", "main.ts", "main.js", "server.js", "server.ts", "app.js", "app.ts", "main.go", "main.rs"}
TEST_PATTERNS = (re.compile(r"(^|/)tests?/"), re.compile(r"(^|/)__tests__/"), re.compile(r"(^|/)test_[^/]+\.py$"),
                 re.compile(r"_test\.(py|go)$"), re.compile(r"\.(test|spec)\.[jt]sx?$"), re.compile(r"(^|/)e2e/"))
DOC_NAMES = re.compile(r"^(readme|contributing|security|changelog|architecture|design|install|setup|usage|code_of_conduct|"
                       r"getting[-_]started|development|deploy(ment)?)([.-].*)?$", re.I)
FRAMEWORKS = {
    # dependency name (lower-case) -> (framework, area)
    "fastapi": ("FastAPI", "web"), "django": ("Django", "web"), "flask": ("Flask", "web"), "starlette": ("Starlette", "web"),
    "sqlalchemy": ("SQLAlchemy", "data"), "alembic": ("Alembic", "data"), "pydantic": ("Pydantic", "validation"),
    "celery": ("Celery", "jobs"), "pytest": ("pytest", "testing"), "next": ("Next.js", "web"), "react": ("React", "ui"),
    "vue": ("Vue", "ui"), "@angular/core": ("Angular", "ui"), "svelte": ("Svelte", "ui"), "express": ("Express", "web"),
    "@nestjs/core": ("NestJS", "web"), "fastify": ("Fastify", "web"), "prisma": ("Prisma", "data"), "@prisma/client": ("Prisma", "data"),
    "typeorm": ("TypeORM", "data"), "sequelize": ("Sequelize", "data"), "jest": ("Jest", "testing"), "vitest": ("Vitest", "testing"),
    "@playwright/test": ("Playwright", "testing"), "tailwindcss": ("Tailwind CSS", "ui"), "vite": ("Vite", "build"),
    "github.com/gin-gonic/gin": ("Gin", "web"), "github.com/labstack/echo/v4": ("Echo", "web"), "gorm.io/gorm": ("GORM", "data"),
    "actix-web": ("Actix Web", "web"), "axum": ("Axum", "web"), "rocket": ("Rocket", "web"), "tokio": ("Tokio", "runtime"),
    "rails": ("Ruby on Rails", "web"), "laravel/framework": ("Laravel", "web"),
    "org.springframework.boot:spring-boot-starter-web": ("Spring Boot", "web"),
}


def is_test_path(path: str) -> bool:
    return any(p.search(path) for p in TEST_PATTERNS)


def is_doc_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.endswith(DOC_EXT) and (path.startswith(("docs/", "doc/")) or "/docs/" in path or bool(DOC_NAMES.match(name))
                                       or "/adr/" in path or path.startswith("adr/"))


@dataclass
class DocInfo:
    path: str
    title: str
    headings: list[tuple[str, int]]
    summary: str
    category: str
    lines: int


@dataclass
class Facts:
    total_files: int
    index_truncated: bool
    language_files: Counter
    language_bytes: Counter
    language_examples: dict[str, list[str]]
    layout: Counter
    configs: list[tuple[str, str, str]]
    manifests: list[Manifest]
    lockfiles: dict[str, list[str]]
    frameworks: dict[str, tuple[str, str, str, int | None]]  # name -> (area, ecosystem, manifest path, line)
    outlines: dict[str, Outline]
    edges: list[tuple[str, str, int]]  # (from path, to path, line)
    externals: dict[str, list[tuple[str, int]]]  # package -> [(path, line)]
    test_files: list[str]
    docs: list[DocInfo]
    injections: list[tuple[str, int, str]]  # (path, line, pattern)
    source_total: int
    source_read: int
    unread_sources: int
    texts: dict[str, TextFile] = field(default_factory=dict)


def _read(access: BoundedSnapshotAccess, path: str, texts: dict[str, TextFile]) -> TextFile | None:
    if path in texts:
        return texts[path]
    text = access.read_text(path)
    if text is not None:
        texts[path] = text
    return text


def _doc_info(text: TextFile) -> DocInfo:
    """Title, headings (with lines) and the first prose paragraph (outside code fences and badges)."""
    headings: list[tuple[str, int]] = []
    paragraph: list[str] = []
    paragraph_done = in_code = False
    for number, line in enumerate(text.text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if m := re.match(r"^(#{1,3})\s+(.+)$", stripped):
            if len(headings) < 20:
                headings.append((m.group(2).strip()[:120], number))
            paragraph_done = paragraph_done or bool(paragraph)
        elif not stripped:
            paragraph_done = paragraph_done or bool(paragraph)
        elif not paragraph_done and not stripped.startswith(("<", "[![", "![", "|", "---")):
            paragraph.append(stripped)
    title = headings[0][0] if headings else text.path.rsplit("/", 1)[-1]
    summary = " ".join(paragraph)[:500]
    blob = (text.path + " " + " ".join(h for h, _ in headings)).lower()
    category = ("readme" if text.path.rsplit("/", 1)[-1].lower().startswith("readme") else
                "setup" if re.search(r"install|setup|getting.started|quick.?start", blob) else
                "architecture" if re.search(r"architect|design|adr", blob) else
                "api" if re.search(r"\bapi\b|endpoint", blob) else
                "contributing" if "contribut" in blob else "security" if "security" in blob else
                "changelog" if "changelog" in blob or "release" in blob else "other")
    return DocInfo(text.path, title, headings, summary, category, text.lines)


def compute_facts(access: BoundedSnapshotAccess) -> Facts:
    if "facts" in access.cache:
        return access.cache["facts"]
    index = access.index()
    files = list(index.files.values())
    paths = index.paths()
    counts, sizes, examples = language_stats(files)
    texts: dict[str, TextFile] = {}

    manifest_paths = [p for p in paths if manifest_ecosystem(p)]
    config_list = config_files(paths)
    doc_paths = sorted((p for p in paths if is_doc_path(p)), key=lambda p: (p.count("/"), p))
    sources = [p for p in paths if p.endswith(SOURCE_EXT)]
    priority_sources = sorted(sources, key=lambda p: (
        0 if p.rsplit("/", 1)[-1] in ENTRY_NAMES else 1 if ROUTE_HINT.search(p.rsplit("/", 1)[-1]) else 2,
        1 if is_test_path(p) else 0, p.count("/"), p))
    tests = [p for p in paths if is_test_path(p) and p.endswith(SOURCE_EXT)]

    manifests = []
    for p in manifest_paths[:100]:
        if (t := _read(access, p, texts)) is not None:
            manifests.append(parse_manifest(p, t.text))
    for p, _cat, _desc in config_list[:100]:
        _read(access, p, texts)
    docs = []
    for p in doc_paths[:60]:
        if (t := _read(access, p, texts)) is not None:
            docs.append(_doc_info(t))
    outlines: dict[str, Outline] = {}
    for p in priority_sources + [t for t in tests if t not in priority_sources]:
        t = _read(access, p, texts)
        if t is None:
            if access.stats.budget_exhausted:
                break
            continue
        if (o := outline(p, t.text)) is not None:
            outlines[p] = o

    # Frameworks from declared dependencies (exact manifest line as evidence).
    frameworks: dict[str, tuple[str, str, str, int | None]] = {}
    for m in manifests:
        for d in m.dependencies:
            hit = FRAMEWORKS.get(d.name.lower())
            if hit and hit[0] not in frameworks:
                frameworks[hit[0]] = (hit[1], m.ecosystem, m.path, d.line)
    lockfiles: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        for eco, names in LOCKFILES.items():
            if p.rsplit("/", 1)[-1] in names:
                lockfiles[eco].append(p)

    # Import graph.
    py_map = python_module_map(paths)
    path_set = set(paths)
    alias_roots = sorted({posixpath.dirname(p) for p in paths if p.rsplit("/", 1)[-1] in ("tsconfig.json", "package.json")},
                         key=len, reverse=True)
    internal_roots = frozenset({p.split("/")[0] for p in paths if "/" in p}
                               | {p.split("/")[1] for p in paths if p.startswith(("src/", "lib/")) and p.count("/") >= 2}
                               | {p.rsplit("/", 1)[-1][:-3] for p in paths if p.endswith(".py") and "/" not in p})
    seen_edges: set[tuple[str, str, int]] = set()
    edges: list[tuple[str, str, int]] = []
    externals: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for p, o in outlines.items():
        for spec, line, level in o.imports:
            if o.language == "Python":
                target = resolve_python(spec, level, p, py_map)
                ext = None if target else external_python(spec, level, internal_roots)
            elif o.language in ("JavaScript", "TypeScript"):
                target = resolve_js(spec, p, path_set, alias_roots)
                ext = None if target else external_js(spec)
            else:
                target, ext = None, None
            if target and target != p:
                if (p, target, line) not in seen_edges:
                    seen_edges.add((p, target, line))
                    edges.append((p, target, line))
            elif ext and len(externals[ext]) < 5 and (p, line) not in externals[ext]:
                externals[ext].append((p, line))

    injections: list[tuple[str, int, str]] = []
    for p, t in texts.items():
        for line, name in find_injection_lines(t.text, max_hits=5):
            injections.append((p, line, name))
            if len(injections) >= 50:
                break

    source_read = sum(1 for p in sources if p in outlines)
    facts = Facts(
        total_files=len(paths), index_truncated=index.truncated, language_files=counts, language_bytes=sizes,
        language_examples=examples, layout=top_level_layout(paths), configs=config_list, manifests=manifests,
        lockfiles=dict(lockfiles), frameworks=frameworks, outlines=outlines, edges=edges, externals=dict(externals),
        test_files=tests, docs=docs, injections=injections, source_total=len(sources), source_read=source_read,
        unread_sources=len(sources) - source_read, texts=texts,
    )
    access.cache["facts"] = facts
    return facts


def important_files(facts: Facts, limit: int = 15) -> list[tuple[str, float, list[str]]]:
    """(path, score, reasons) ranked by static signals. A heuristic ordering, not a judgement of quality."""
    score: Counter = Counter()
    reasons: dict[str, list[str]] = defaultdict(list)

    def add(path: str, points: float, why: str) -> None:
        score[path] += points
        if why not in reasons[path]:
            reasons[path].append(why)

    for m in facts.manifests:
        add(m.path, 5, "dependency manifest")
    for doc in facts.docs:
        if doc.category == "readme":
            add(doc.path, 4 - min(doc.path.count("/"), 3), "README")
    for p, o in facts.outlines.items():
        if o.entrypoints:
            add(p, 5, "entry point")
        if o.routes:
            add(p, 3 + min(len(o.routes), 5) * 0.2, f"{len(o.routes)} HTTP route(s)")
        if o.tables:
            add(p, 3, "data model / schema")
    fan_in = Counter(dst for _src, dst, _line in facts.edges)
    for p, n in fan_in.items():
        if n >= 2:
            add(p, min(n, 10) * 0.5, f"imported by {n} file(s)")
    for p, _cat, _desc in facts.configs:
        add(p, 1.5, "configuration")
    ranked = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [(p, round(s, 2), reasons[p]) for p, s in ranked]
