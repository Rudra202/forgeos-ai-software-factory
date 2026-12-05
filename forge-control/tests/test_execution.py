import pytest

from forge_control.execution import (
    DisabledRunner,
    ExecutionMode,
    ExecutionRequest,
    ExecutionRunner,
    ResourceLimits,
)


def test_disabled_runner_executes_nothing() -> None:
    runner = DisabledRunner()
    assert isinstance(runner, ExecutionRunner)
    result = runner.run(ExecutionRequest(command=("pytest",), files={"a.py": "x = 1"}))
    assert result.status == "skipped"
    assert result.executed_code is False
    assert result.mode is ExecutionMode.DISABLED


def test_default_limits_disable_network() -> None:
    assert ResourceLimits().network is False


@pytest.mark.parametrize(
    "path",
    ["/etc/passwd", "../escape.py", "a/../../b.py", "C:/win.py", "c:evil.py", "a\\b.py", "", "nul\x00.py"],
)
def test_request_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(ValueError):
        ExecutionRequest(command=("true",), files={path: ""})


def test_request_accepts_nested_relative_paths() -> None:
    ExecutionRequest(command=("true",), files={"src/pkg/mod.py": "x = 1"})


def test_request_rejects_oversized_file() -> None:
    with pytest.raises(ValueError):
        ExecutionRequest(command=("true",), files={"big.txt": "x" * 1_000_001})


@pytest.mark.parametrize(
    "kwargs", [{"timeout_s": 0}, {"memory_mb": 10}, {"cpus": 16}, {"pids": 1}]
)
def test_limits_validation(kwargs) -> None:
    with pytest.raises(ValueError):
        ResourceLimits(**kwargs)
