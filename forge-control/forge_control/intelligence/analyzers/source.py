"""Source outlines (symbols, imports, entry points, routes, ORM tables) and import-graph resolution.

Python is parsed with ``ast`` (parsing only: nothing is imported, compiled to bytecode or executed; deep or
invalid input is caught). JavaScript/TypeScript and Go use line-oriented patterns, so results there are
heuristic. Every item carries the 1-based line it was found on.
"""

from __future__ import annotations

import ast
import posixpath
import re
import sys
from dataclasses import dataclass, field

PY_EXT = (".py",)
JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "route", "api_route", "websocket", "all"}
APP_FACTORIES = {"FastAPI": "FastAPI application", "Flask": "Flask application", "Starlette": "Starlette application",
                 "APIRouter": "FastAPI router", "Blueprint": "Flask blueprint", "Celery": "Celery application"}


@dataclass
class Symbol:
    kind: str  # class | function | method | interface | type | const
    name: str
    line: int
    end_line: int
    detail: str = ""


@dataclass
class Outline:
    path: str
    language: str
    imports: list[tuple[str, int, int]] = field(default_factory=list)  # (module/spec, line, level)
    symbols: list[Symbol] = field(default_factory=list)
    docstring: str = ""
    entrypoints: list[tuple[str, int]] = field(default_factory=list)  # (description, line)
    routes: list[tuple[str, str, int]] = field(default_factory=list)  # (METHOD, path, line)
    tables: list[tuple[str, str, int]] = field(default_factory=list)  # (table/model, framework, line)
    parse_error: str | None = None


def _first_line(doc: str | None) -> str:
    return (doc or "").strip().splitlines()[0][:200] if (doc or "").strip() else ""


def outline_python(path: str, text: str) -> Outline:
    out = Outline(path, "Python")
    try:
        tree = ast.parse(text, filename=path)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        out.parse_error = type(exc).__name__
        return out
    out.docstring = _first_line(ast.get_docstring(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.imports += [(a.name, node.lineno, 0) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.imports.append((node.module or "", node.lineno, node.level))
            # "from pkg import mod" may import a submodule (also in namespace packages without __init__.py).
            out.imports += [(f"{node.module}.{a.name}" if node.module else a.name, node.lineno, node.level)
                            for a in node.names if a.name != "*"]
        elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name) \
                and node.test.left.id == "__name__" and any(isinstance(c, ast.Constant) and c.value == "__main__"
                                                            for c in node.test.comparators):
            out.entrypoints.append(("`if __name__ == \"__main__\"` script entry point", node.lineno))
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name in APP_FACTORIES:
                out.entrypoints.append((f"{APP_FACTORIES[name]} created", node.lineno))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.symbols.append(Symbol("function", node.name, node.lineno, node.end_lineno or node.lineno,
                                      _first_line(ast.get_docstring(node))))
            _routes_from_decorators(node, out)
        elif isinstance(node, ast.ClassDef):
            bases = [ast.unparse(b)[:60] for b in node.bases][:5]
            out.symbols.append(Symbol("class", node.name, node.lineno, node.end_lineno or node.lineno,
                                      (f"bases: {', '.join(bases)}. " if bases else "") + _first_line(ast.get_docstring(node))))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.symbols.append(Symbol("method", f"{node.name}.{item.name}", item.lineno,
                                              item.end_lineno or item.lineno, _first_line(ast.get_docstring(item))))
                    _routes_from_decorators(item, out)
                elif isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in item.targets) \
                        and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                    out.tables.append((item.value.value, "SQLAlchemy", item.lineno))
            if any(b in ("models.Model", "Model") for b in bases) and "django" in text[:5000].lower():
                out.tables.append((node.name, "Django", node.lineno))
    return out


def _routes_from_decorators(node: ast.FunctionDef | ast.AsyncFunctionDef, out: Outline) -> None:
    for dec in node.decorator_list:
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in HTTP_METHODS \
                and dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
            method = dec.func.attr.upper()
            if method in ("ROUTE", "API_ROUTE"):
                methods = next((kw.value for kw in dec.keywords if kw.arg == "methods"), None)
                method = ",".join(e.value for e in methods.elts if isinstance(e, ast.Constant))[:40] \
                    if isinstance(methods, (ast.List, ast.Tuple)) else "GET"
            out.routes.append((method, dec.args[0].value[:200], dec.lineno))


_JS_IMPORT = re.compile(r"""(?:^|\s)(?:import\s+(?:[^'"]*?\s+from\s+)?|export\s+[^'"]*?\s+from\s+)['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\)""")
_JS_SYMBOL = re.compile(r"^\s*export\s+(default\s+)?(async\s+)?(function\*?|class|interface|type|const|let|enum)\s+([A-Za-z_$][\w$]*)")
_JS_LOCAL = re.compile(r"^\s*(async\s+)?(function|class)\s+([A-Za-z_$][\w$]*)")
_JS_ROUTE = re.compile(r"""\b(app|router|server|api)\.(get|post|put|patch|delete|all|head|options)\(\s*['"`]([^'"`]+)['"`]""")
_NEXT_HANDLER = re.compile(r"^\s*export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b")


def outline_js(path: str, text: str) -> Outline:
    out = Outline(path, "TypeScript" if path.endswith((".ts", ".tsx")) else "JavaScript")
    route_base = next_route_path(path)
    for number, line in enumerate(text.splitlines(), start=1):
        if len(line) > 2000:
            continue
        for m in _JS_IMPORT.finditer(line):
            out.imports.append((m.group(1) or m.group(2), number, 0))
        if m := _JS_SYMBOL.match(line):
            kind = {"function": "function", "function*": "function", "class": "class", "interface": "interface",
                    "type": "type", "enum": "type"}.get(m.group(3), "const")
            out.symbols.append(Symbol(kind, m.group(4), number, number, "exported" + (" default" if m.group(1) else "")))
        elif m := _JS_LOCAL.match(line):
            out.symbols.append(Symbol("class" if m.group(2) == "class" else "function", m.group(3), number, number))
        for m in _JS_ROUTE.finditer(line):
            out.routes.append((m.group(2).upper(), m.group(3)[:200], number))
        if route_base is not None and (m := _NEXT_HANDLER.match(line)):
            out.routes.append((m.group(1), route_base, number))
        if re.search(r"\b(app|server)\.listen\(", line):
            out.entrypoints.append(("HTTP server listen call", number))
    return out


def outline_go(path: str, text: str) -> Outline:
    out = Outline(path, "Go")
    is_main = re.search(r"^package\s+main\b", text, re.M) is not None
    for number, line in enumerate(text.splitlines(), start=1):
        if m := re.match(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", line):
            out.symbols.append(Symbol("function", m.group(1), number, number))
            if is_main and m.group(1) == "main":
                out.entrypoints.append(("Go `func main` in package main", number))
        if m := re.search(r"""\.(GET|POST|PUT|PATCH|DELETE|HandleFunc|Handle)\(\s*"([^"]+)\"""", line):
            out.routes.append(("ANY" if m.group(1).startswith("Handle") else m.group(1), m.group(2)[:200], number))
        if m := re.match(r'^\s*"([^"]+)"\s*$', line) or re.match(r'^import\s+"([^"]+)"', line):
            out.imports.append((m.group(1), number, 0))
    return out


def outline(path: str, text: str) -> Outline | None:
    if path.endswith(PY_EXT):
        return outline_python(path, text)
    if path.endswith(JS_EXT):
        return outline_js(path, text)
    if path.endswith(".go"):
        return outline_go(path, text)
    return None


def next_route_path(path: str) -> str | None:
    """URL path of a Next.js App Router ``route.(ts|js)`` file or ``pages/api`` file, else None."""
    parts = path.split("/")
    name = parts[-1]
    if "app" in parts and name.split(".")[0] == "route" and name.endswith(JS_EXT):
        segs = parts[parts.index("app") + 1:-1]
    elif "pages" in parts and len(parts) > parts.index("pages") + 1 and parts[parts.index("pages") + 1] == "api":
        segs = parts[parts.index("pages") + 1:]
        segs[-1] = segs[-1].rsplit(".", 1)[0]
        if segs[-1] == "index":
            segs = segs[:-1]
    else:
        return None
    segs = [s for s in segs if not (s.startswith("(") and s.endswith(")"))]
    return "/" + "/".join(segs)


# --- import graph ----------------------------------------------------------------------------------------

_STDLIB = frozenset(sys.stdlib_module_names)
_JS_RESOLVE = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js", "/index.jsx")


def python_module_map(paths) -> dict[str, str]:
    """Dotted module name -> path, for every .py file (also without a leading ``src.``)."""
    mapping: dict[str, str] = {}
    for p in paths:
        if not p.endswith(".py"):
            continue
        dotted = p[:-3].replace("/", ".")
        if dotted.endswith(".__init__"):
            dotted = dotted[: -len(".__init__")]
        mapping.setdefault(dotted, p)
        for root in ("src.", "lib."):
            if dotted.startswith(root):
                mapping.setdefault(dotted[len(root):], p)
        # Top-level packages inside service folders (e.g. "forge-api/app/x.py" importable as "app.x").
        parts = dotted.split(".")
        for i in range(1, min(len(parts) - 1, 3)):
            mapping.setdefault(".".join(parts[i:]), p)
    return mapping


def resolve_python(module: str, level: int, from_path: str, mapping: dict[str, str]) -> str | None:
    if level:
        package = from_path.rsplit("/", 1)[0].replace("/", ".") if "/" in from_path else ""
        base = package.split(".")
        if level > 1:
            base = base[: -(level - 1)] if level - 1 <= len(base) else []
        module = ".".join([p for p in base if p] + ([module] if module else []))
    parts = module.split(".")
    for i in range(len(parts), 0, -1):
        if (hit := mapping.get(".".join(parts[:i]))) is not None:
            return hit
    return None


def external_python(module: str, level: int, internal_roots: frozenset[str] = frozenset()) -> str | None:
    """Third-party top-level package name, or None (relative, stdlib, or a directory of this repository)."""
    top = module.split(".")[0]
    return None if level or not top or top in _STDLIB or top in internal_roots else top


def resolve_js(spec: str, from_path: str, path_set: set[str], alias_roots: list[str]) -> str | None:
    if spec.startswith("."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(from_path), spec))
    elif spec.startswith("@/") or spec.startswith("~/"):
        root = next((r for r in alias_roots if from_path.startswith(r + "/") or r == ""), "")
        base = posixpath.normpath(posixpath.join(root, spec[2:])) if root else spec[2:]
    else:
        return None
    if base.startswith(".."):
        return None
    for ext in _JS_RESOLVE:
        if (candidate := base + ext) in path_set:
            return candidate
    return None


def external_js(spec: str) -> str | None:
    if spec.startswith((".", "/", "@/", "~/", "node:")):
        return None
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def component_of(path: str) -> str:
    """Coarse module/component a file belongs to (for architecture relationships)."""
    parts = path.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0] in {"src", "lib", "app", "packages", "apps", "services", "internal", "pkg", "cmd", "modules"} and len(parts) > 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]
