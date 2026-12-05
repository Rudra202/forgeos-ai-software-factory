"""Enforce ForgeOS module boundaries by static import analysis (no code is imported/executed).

Rules:
  1. forge-control must not import forge-api (`app`), web frameworks, DB drivers or vendor SDKs.
     Dependency direction is forge-api -> forge-control only.
  2. forge-ui must not contain Python, and forge-api/forge-control must not import UI code
     (trivially true today; kept as a guard).

Usage:  python scripts/check_boundaries.py      (exit code 1 on violation)
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_IN_CONTROL = {
    "app",  # forge-api package
    "fastapi",
    "starlette",
    "uvicorn",
    "pydantic_settings",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "psycopg2",
}


def imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def check(root: Path = ROOT) -> list[str]:
    violations: list[str] = []
    control_pkg = root / "forge-control" / "forge_control"
    for py in sorted(control_pkg.rglob("*.py")):
        bad = imported_roots(py) & FORBIDDEN_IN_CONTROL
        for name in sorted(bad):
            violations.append(f"{py.relative_to(root)}: forge-control must not import '{name}'")
    ui = root / "forge-ui"
    for py in sorted(p for p in ui.rglob("*.py") if "node_modules" not in p.parts):
        violations.append(f"{py.relative_to(root)}: Python code does not belong in forge-ui")
    return violations


def main() -> int:
    violations = check()
    for v in violations:
        print(f"BOUNDARY VIOLATION: {v}")
    if not violations:
        print("Module boundaries OK")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
