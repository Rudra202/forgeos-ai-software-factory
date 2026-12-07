"""Deterministic static inspection of a generated app. Nothing is executed, installed, compiled or imported.

``inspect_app(files)`` reads the in-memory file set and returns findings (coordination contract §3.2/§3.3)::

    {"id": "I1", "severity": "error"|"warning"|"info", "path": str|None, "message": str,
     "source": "inspection", "category": str, "line": int|None, "evidence": str}

Each finding names the file and, where there is one, the line and a short redacted excerpt it is based on, so a
user can check it. The checks are heuristics over text (regular expressions, JSON parsing, path resolution); they
can miss problems and they are *not* a substitute for compiling or running the app's tests, which ForgeOS does not
do.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable

from forge_control.appbuilder.files import AppFile
from forge_control.intelligence.redaction import _PEM, _TOKENS, _URL_CREDENTIALS, redact

ALLOWED_DEPENDENCIES = frozenset({"next", "react", "react-dom", "typescript"})
CODE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_RESOLVE_SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".css", ".scss", ".svg",
                     "/index.ts", "/index.tsx", "/index.js", "/index.jsx")
_NODE_BUILTINS = frozenset({"fs", "path", "os", "crypto", "url", "util", "stream", "events", "http", "https",
                            "child_process", "buffer", "zlib", "net", "tls", "dns", "assert", "querystring"})

_IMPORT_PATTERNS = (
    re.compile(r"""\bfrom\s+['"]([^'"\n]+)['"]"""),
    re.compile(r"""^\s*import\s+['"]([^'"\n]+)['"]"""),
    re.compile(r"""\bimport\(\s*['"]([^'"\n]+)['"]\s*\)"""),
    re.compile(r"""\brequire\(\s*['"]([^'"\n]+)['"]\s*\)"""),
)
_PLACEHOLDERS = re.compile(
    r"(?i)(TODO:?\s*implement|\.\.\.\s*rest of|rest of (?:the )?(?:code|component|file|implementation)|"
    r"/\*\s*placeholder\s*\*/|implementation goes here|//\s*\.\.\.\s*$)")
_CLIENT_ONLY = re.compile(r"\buse(?:State|Effect|Reducer|Ref|Context|Memo|Callback|LayoutEffect|Transition)\s*\(|"
                          r"\bon[A-Z][A-Za-z]+=\{")
_USE_CLIENT = re.compile(r"""^\s*(?:(?://[^\n]*|/\*[\s\S]*?\*/)\s*)*['"]use client['"]""")
_DEFAULT_EXPORT = re.compile(r"\bexport\s+default\b")
_ROUTE_FILE = re.compile(r"^(?:src/)?app/(?:(.*)/)?(page|layout)\.(?:tsx|ts|jsx|js)$")

# High-confidence credential formats only, reused from the redaction module (its assignment heuristic is not used:
# it has too many false positives in UI code, e.g. ``const token = useState('')`` or a "password" form field).
_CREDENTIALS = (("private_key", _PEM), *_TOKENS, ("url_password", _URL_CREDENTIALS))

MAX_FINDINGS = 200


def _excerpt(line: str) -> str:
    text = redact(" ".join(line.split())).text
    return text if len(text) <= 160 else text[:159] + "…"


def find_credentials(text: str) -> list[tuple[str, int]]:
    """Return ``(kind, line number)`` for every high-confidence credential in ``text``."""
    out = []
    for kind, pattern in _CREDENTIALS:
        for m in pattern.finditer(text):
            out.append((kind, text.count("\n", 0, m.start()) + 1))
    return out


def page_routes(paths: Iterable[str]) -> set[str]:
    """Routes served by ``app/**/page.*`` files; route groups ``(x)`` and slots ``@x`` add no URL segment and
    dynamic segments are normalised to ``[]``."""
    routes = set()
    for p in paths:
        m = _ROUTE_FILE.match(p)
        if not m or m.group(2) != "page":
            continue
        segs = [s for s in (m.group(1) or "").split("/") if s and not (s.startswith("(") and s.endswith(")"))
                and not s.startswith("@")]
        routes.add(normalise_route("/" + "/".join(segs)))
    return routes


def normalise_route(route: str) -> str:
    segs = [("[]" if s.startswith("[") and s.endswith("]") else s.lower()) for s in route.strip().split("/") if s]
    return "/" + "/".join(segs)


class _Findings:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, severity: str, category: str, path: str | None, message: str, *, line: int | None = None,
            evidence: str = "") -> None:
        if len(self.items) >= MAX_FINDINGS:
            return
        self.items.append({"id": f"I{len(self.items) + 1}", "severity": severity, "path": path,
                           "message": message[:300], "source": "inspection", "category": category, "line": line,
                           "evidence": evidence})


def _alias_targets(by_path: dict[str, AppFile]) -> list[str] | None:
    """Targets of the ``@/*`` path alias from tsconfig/jsconfig (e.g. ``["./*"]``), or None when not configured."""
    for name in ("tsconfig.json", "jsconfig.json"):
        f = by_path.get(name)
        if f is None:
            continue
        try:
            paths = json.loads(f.content).get("compilerOptions", {}).get("paths", {})
        except (ValueError, AttributeError):
            return None
        targets = paths.get("@/*") if isinstance(paths, dict) else None
        if isinstance(targets, list) and all(isinstance(t, str) for t in targets):
            return targets
    return None


def _resolves(target: str, keys: set[str]) -> bool:
    return any((target + suffix).lower() in keys for suffix in _RESOLVE_SUFFIXES)


def _package_name(spec: str) -> str:
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]


def inspect_app(files: list[AppFile], *, expected_routes: Iterable[str] = ()) -> list[dict]:
    """Static checks over a complete file set. ``expected_routes`` (e.g. from the requirements) are checked for a
    matching ``app/**/page.*`` file."""
    found = _Findings()
    by_path = {f.path: f for f in files}
    keys = {f.path.lower() for f in files}
    declared: set[str] = set()

    pkg = by_path.get("package.json")
    if pkg is None:
        found.add("error", "structure", "package.json", "package.json is missing")
    else:
        try:
            data = json.loads(pkg.content)
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            found.add("error", "invalid_json", "package.json", "package.json is not a valid JSON object")
            data = {}
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        for script in ("dev", "build"):
            if not isinstance(scripts.get(script), str) or not scripts.get(script):
                found.add("error", "structure", "package.json", f"package.json has no '{script}' script")
        for section in ("dependencies", "devDependencies"):
            deps = data.get(section)
            if not isinstance(deps, dict):
                continue
            for dep in deps:
                declared.add(str(dep))
                if dep not in ALLOWED_DEPENDENCIES and not str(dep).startswith("@types/"):
                    found.add("warning", "dependency", "package.json",
                              f"Dependency '{str(dep)[:60]}' is outside the allowed list", evidence=str(dep)[:60])

    alias = _alias_targets(by_path)
    for f in files:
        lower = f.path.lower()
        if not f.content.strip():
            found.add("warning", "empty_file", f.path, "File is empty")
            continue
        for kind, line in find_credentials(f.content):
            found.add("error", "credential", f.path, f"File contains what looks like a credential ({kind})",
                      line=line, evidence=f"[REDACTED:{kind}]")
        if lower.endswith(".json") and f.path != "package.json":
            try:
                json.loads(f.content)
            except ValueError:
                found.add("error", "invalid_json", f.path, "File is not valid JSON")
        if not lower.endswith(CODE_EXTENSIONS):
            continue
        lines = f.content.splitlines()
        for number, text in enumerate(lines, 1):
            if _PLACEHOLDERS.search(text):
                found.add("warning", "incomplete_code", f.path, "Placeholder marker: the code may be incomplete",
                          line=number, evidence=_excerpt(text))
            for pattern in _IMPORT_PATTERNS:
                for m in pattern.finditer(text):
                    _check_import(found, f.path, m.group(1), number, text, keys, alias, declared)
        route = _ROUTE_FILE.match(f.path)
        if route:
            if not _DEFAULT_EXPORT.search(f.content):
                found.add("error", "structure", f.path, f"Next.js {route.group(2)} file has no default export")
            client = _CLIENT_ONLY.search(f.content)
            if client and not _USE_CLIENT.match(f.content):
                number = f.content.count("\n", 0, client.start()) + 1
                found.add("warning", "client_component", f.path,
                          "Uses React hooks or event handlers without 'use client'", line=number,
                          evidence=_excerpt(lines[number - 1]))
        elif lower.startswith(("app/", "src/app/")) and lower.endswith((".tsx", ".jsx")):
            client = _CLIENT_ONLY.search(f.content)
            if client and not _USE_CLIENT.match(f.content):
                number = f.content.count("\n", 0, client.start()) + 1
                found.add("warning", "client_component", f.path,
                          "Uses React hooks or event handlers without 'use client'", line=number,
                          evidence=_excerpt(lines[number - 1]))

    if not any(p in by_path for p in ("app/page.tsx", "src/app/page.tsx", "app/page.jsx", "app/page.js")):
        found.add("error", "structure", None, "The app has no home page (app/page.tsx)")
    routes = page_routes(by_path)
    for route in dict.fromkeys(normalise_route(r) for r in expected_routes):
        if route not in routes:
            found.add("error", "missing_page", None, f"No page implements the required route {route}",
                      evidence=route)
    return found.items


def _check_import(found: _Findings, path: str, spec: str, number: int, text: str, keys: set[str],
                  alias: list[str] | None, declared: set[str]) -> None:
    evidence = _excerpt(text)
    if spec.startswith(("./", "../")) or spec in (".", ".."):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        if target.startswith("../") or target == "..":
            found.add("error", "unresolved_import", path, f"Import '{spec[:80]}' points outside the project",
                      line=number, evidence=evidence)
        elif not _resolves(target, keys):
            found.add("error", "unresolved_import", path, f"Import '{spec[:80]}' does not resolve to a file",
                      line=number, evidence=evidence)
        return
    if spec.startswith("@/"):
        if alias is None:
            found.add("error", "unresolved_import", path,
                      f"Import '{spec[:80]}' uses the '@/' alias, which tsconfig.json does not define",
                      line=number, evidence=evidence)
            return
        rest = spec[2:]
        for t in alias:
            base = posixpath.normpath(t.replace("*", rest))
            if not base.startswith("..") and _resolves(base, keys):
                return
        found.add("error", "unresolved_import", path, f"Import '{spec[:80]}' does not resolve to a file",
                  line=number, evidence=evidence)
        return
    if spec.startswith("node:") or spec.split("/")[0] in _NODE_BUILTINS:
        return
    package = _package_name(spec)
    if declared and package not in declared:
        found.add("error", "dependency", path, f"Imports package '{package[:60]}', which package.json does not "
                  "declare", line=number, evidence=evidence)
