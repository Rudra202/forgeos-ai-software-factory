"""Persisted per-step AI reasoning (engineering worker): bounded, display-only, and complete for prompted agents."""

import json

from forge_control.contracts import StepResult, StepStatus

from app.services.engineering_worker import MAX_REASONING_OUTPUT_CHARS, _reasoning_summary, _trace_of

TRACE = {"trace_id": "abc123", "usage": {"input_tokens": 10, "output_tokens": 5}, "duration_ms": 42}


def _prompted(status=StepStatus.SUCCEEDED, **fields):
    data = {**fields, "provider": "groq", "model": "openai/gpt-oss-120b", "simulated": False, "trace": dict(TRACE)}
    return StepResult(status=status, summary="s", data=data, error=None if status == StepStatus.SUCCEEDED else "boom")


def test_prompted_agent_output_fields_are_persisted_with_trace_metadata() -> None:
    result = _prompted(risk_summary="Low risk", findings=["No SQL built from input"], fixes=[],
                       diff_excerpt="--- a/x\n+++ b/x", diff_truncated=False)
    saved = _reasoning_summary(_trace_of(result))
    assert saved["status"] == "succeeded" and saved["trace_id"] == "abc123"
    assert saved["provider"] == "groq" and saved["model"] == "openai/gpt-oss-120b" and saved["simulated"] is False
    assert saved["usage"] == {"input_tokens": 10, "output_tokens": 5} and saved["duration_ms"] == 42
    output = json.loads(saved["output"])
    assert output == {"risk_summary": "Low risk", "findings": ["No SQL built from input"], "fixes": []}
    # Metadata and bulky diff text are not repeated inside the output.
    assert not {"trace", "provider", "diff_excerpt", "diff_truncated"} & output.keys()
    # The step's own data is left untouched (findings stay where the workflow reads them).
    assert result.data["findings"] == ["No SQL built from input"] and "trace" in result.data


def test_failed_prompted_agent_has_no_output_and_keeps_error() -> None:
    saved = _reasoning_summary(_trace_of(_prompted(status=StepStatus.FAILED)))
    assert saved["status"] == "failed" and "output" not in saved and saved["error"] == "boom"


def test_reasoning_trace_is_preferred_and_output_is_bounded() -> None:
    reasoning = {**TRACE, "status": "succeeded", "provider": "groq", "model": "m", "output": {"x": "y" * 10_000}}
    result = StepResult(status=StepStatus.SUCCEEDED, summary="s", data={"reasoning": reasoning, "trace": {"trace_id": "z"}})
    saved = _reasoning_summary(_trace_of(result))
    assert saved["trace_id"] == "abc123" and len(saved["output"]) == MAX_REASONING_OUTPUT_CHARS


def test_steps_without_ai_have_no_reasoning() -> None:
    assert _trace_of(StepResult(status=StepStatus.SUCCEEDED, summary="s", data={"files": 3})) is None
    assert _reasoning_summary(None) is None and _reasoning_summary("not a dict") is None


# --- resume checkpoint consistency (lead integration fix) -----------------------------------------------------------
import pytest  # noqa: E402
from forge_control.workflows.definition import StepDef, WorkflowDefinition  # noqa: E402

from app.services.engineering_worker import _validate_resume  # noqa: E402

WF = WorkflowDefinition(key="wf_test", name="wf", description="", steps=(
    StepDef(key="s_a", agent_key="agent_x", title="A"), StepDef(key="s_b", agent_key="agent_x", title="B", on_error="continue"),
    StepDef(key="s_c", agent_key="agent_x", title="C"), StepDef(key="s_d", agent_key="agent_x", title="D")))
OK = StepResult(status=StepStatus.SUCCEEDED, summary="ok")
FAIL = StepResult(status=StepStatus.FAILED, summary="f", error="e")


def test_resume_accepts_exactly_the_finished_prefix() -> None:
    _validate_resume(WF, 2, {"s_a": OK, "s_b": OK})
    _validate_resume(WF, 3, {"s_a": OK, "s_b": FAIL, "s_c": OK})  # b may fail and continue


@pytest.mark.parametrize(("start", "resumed"), [
    (2, {"s_a": OK}),                              # missing a completed step
    (2, {"s_a": OK, "s_b": OK, "s_c": OK}),            # extra step at/after the failed one (would skip work)
    (2, {"s_a": OK, "s_b": OK, "s_zz": OK}),           # unknown step
    (3, {"s_a": FAIL, "s_b": OK, "s_c": OK}),          # a failed step that must not continue
    (0, {}),                                     # nothing before the failed step
])
def test_resume_rejects_inconsistent_checkpoints(start, resumed) -> None:
    with pytest.raises(ValueError):
        _validate_resume(WF, start, resumed)
