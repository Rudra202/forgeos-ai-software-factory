import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "check_boundaries.py"
_spec = importlib.util.spec_from_file_location("check_boundaries", _SCRIPT)
assert _spec and _spec.loader
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)


def test_repository_respects_boundaries() -> None:
    assert cb.check() == []


def test_detects_forbidden_import(tmp_path: Path) -> None:
    pkg = tmp_path / "forge-control" / "forge_control"
    pkg.mkdir(parents=True)
    (pkg / "bad.py").write_text("from app.core import config\nimport sqlalchemy\n", encoding="utf-8")
    (tmp_path / "forge-ui").mkdir()
    violations = cb.check(tmp_path)
    assert len(violations) == 2
    assert any("'app'" in v for v in violations) and any("'sqlalchemy'" in v for v in violations)


def test_relative_imports_are_not_flagged(tmp_path: Path) -> None:
    pkg = tmp_path / "forge-control" / "forge_control"
    pkg.mkdir(parents=True)
    (pkg / "ok.py").write_text("from .app import x\nimport json\n", encoding="utf-8")
    (tmp_path / "forge-ui").mkdir()
    assert cb.check(tmp_path) == []
