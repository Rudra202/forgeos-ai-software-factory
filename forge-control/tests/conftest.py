from __future__ import annotations

import pytest

from forge_control.contracts import ExecutionContext, LogLevel
from forge_control.decisions import MockDecisionEngine
from forge_control.providers import MockProvider


class ListSink:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, str | None]] = []

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        self.records.append((level, message, step_key))


@pytest.fixture
def sink() -> ListSink:
    return ListSink()


@pytest.fixture
def ctx(sink: ListSink) -> ExecutionContext:
    return ExecutionContext(
        run_id="run-1",
        project_id="proj-1",
        task="Add a health endpoint",
        events=sink,
        provider=MockProvider(),
        decisions=MockDecisionEngine(),
    )
