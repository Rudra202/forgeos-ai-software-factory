import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "llm_readiness.py"
_spec = importlib.util.spec_from_file_location("llm_readiness", _SCRIPT)
assert _spec and _spec.loader
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)
sys.modules.setdefault("llm_readiness", lr)

from app.core.config import Settings  # noqa: E402  (path set up by the script)

FAKE_KEY = "sk-ant-api03-" + "Q" * 40


def run(**kw) -> tuple[int, str]:
    lines: list[str] = []
    code = lr.check(Settings(_env_file=None, **kw), out=lines.append)
    return code, "\n".join(lines)


def test_default_is_honestly_not_ready() -> None:
    code, text = run()
    assert code == 1 and "SIMULATED" in text and "NOT READY" in text and "API_KEY      = NOT SET" in text


def test_missing_key_reports_the_mock_fallback_reason() -> None:
    code, text = run(llm_provider="anthropic", engineering_use_llm=True)
    assert code == 1 and "Mock fallback reason" in text and "FORGE_LLM_API_KEY" in text


def test_configured_provider_is_ready_and_the_key_is_never_printed() -> None:
    pytest.importorskip("anthropic")
    code, text = run(llm_provider="anthropic", llm_api_key=FAKE_KEY, llm_model="claude-opus-5-5",
                     engineering_use_llm=True)
    assert code == 0 and "READY" in text and "model claude-opus-5-5" in text
    assert FAKE_KEY not in text and "Q" * 10 not in text


def test_real_provider_with_generation_off_is_not_ready() -> None:
    pytest.importorskip("anthropic")
    code, text = run(llm_provider="anthropic", llm_api_key=FAKE_KEY)
    assert code == 1 and "AI patch generation    = OFF" in text
