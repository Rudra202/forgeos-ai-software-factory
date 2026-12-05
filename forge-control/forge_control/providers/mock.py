"""Deterministic mock provider.

SIMULATED: this never calls a model. Every completion is marked ``simulated=True`` and every text
value starts with ``[MOCK]``, so mock output can never be mistaken for real AI output. When a
``json_schema`` is requested it returns a schema-conforming object so workflows run end to end.
Tests can inject scripted responses.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from forge_control.providers.base import Completion, CompletionRequest, LLMProvider, ProviderError

Responder = Callable[[CompletionRequest], str]


class MockProvider(LLMProvider):
    name = "mock"
    model = "mock-deterministic-1"

    def __init__(self, responses: Sequence[str] | Responder | None = None) -> None:
        self._responder: Responder | None = responses if callable(responses) else None
        self._queue: list[str] = list(responses) if isinstance(responses, Sequence) else []
        self.calls: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> Completion:
        self.calls.append(request)
        if self._responder is not None:
            text = self._responder(request)
        elif self._queue:
            text = self._queue.pop(0)
        else:
            text = self._default_text(request)
        if request.json_mode and request.json_schema is None:
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"Mock response is not valid JSON: {exc}") from exc
        return Completion(
            text=text,
            provider=self.name,
            model=self.model,
            usage={"input_chars": sum(len(m.content) for m in request.messages), "output_chars": len(text)},
            simulated=True,
        )

    @staticmethod
    def _default_text(request: CompletionRequest) -> str:
        task_line = next(
            (ln for m in request.messages if m.role == "user" for ln in m.content.splitlines() if ln.strip()
             and not ln.lower().startswith("developer task")),
            "",
        )
        preview = " ".join(task_line.split())[:100]
        if request.json_schema:
            obj: dict[str, object] = {}
            for key, kind in request.json_schema.items():
                label = key.replace("_", " ")
                if kind == "string":
                    obj[key] = f"[MOCK] {label} for: {preview}"
                else:
                    obj[key] = [f"[MOCK] {label} {i}: {preview[:60]}" for i in (1, 2)]
            return json.dumps(obj)
        if request.json_mode:
            return json.dumps({"mock": True, "summary": f"[MOCK] Simulated response to: {preview}"})
        return f"[MOCK] Simulated response to: {preview}"
