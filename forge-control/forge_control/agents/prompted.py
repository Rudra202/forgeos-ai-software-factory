"""Shared base for agents whose work is one structured prompt to the configured ``LLMProvider``.

Provider-independent: the agent only sees ``ctx.provider``. Each agent declares an ``output_schema``;
the reply is parsed and validated against it, and the validated fields become ``StepResult.data`` for
later steps. With the mock provider the result is marked ``simulated=True`` and the UI labels it.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from typing import Any, ClassVar

from forge_control.agents.base import Agent
from forge_control.agents.reasoning import GUARD
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.providers.base import CompletionRequest, FieldType, Message, ProviderError
from forge_control.providers.structured import parse_structured

MAX_PREVIOUS_CHARS = 4_000
_META_KEYS = ("provider", "model", "simulated", "trace")
#: Bulky fields agents that need them add explicitly (e.g. the security auditor adds the diff).
_BULK_KEYS = ("diff_excerpt", "diff_truncated")


def handoff(data: Mapping[str, Any]) -> dict[str, Any]:
    """An earlier step's output as later agents see it: no metadata, no bulk, reasoning reduced to its output."""
    out = {k: v for k, v in data.items() if k not in _META_KEYS and k not in _BULK_KEYS and k != "reasoning"}
    reasoning = data.get("reasoning")
    if isinstance(reasoning, Mapping) and reasoning.get("status") == "succeeded":
        out["ai_reasoning"] = reasoning.get("output")
    return out


class PromptedAgent(Agent):
    #: System instructions describing the role.
    instructions: ClassVar[str]
    #: Structured output contract; the first field is used as the step summary.
    output_schema: ClassVar[Mapping[str, FieldType]]
    # Current Claude models think adaptively and thinking tokens count toward max_tokens, so a small
    # cap truncates structured answers (reported as a ProviderError). 16k is the recommended
    # non-streaming ceiling; the timeout leaves room for adaptive thinking on hard tasks.
    max_tokens: ClassVar[int] = 16_000
    timeout_s: ClassVar[float] = 300.0

    def build_prompt(self, ctx: ExecutionContext, inputs: StepInputs) -> str:
        parts = [f"Developer task:\n{ctx.task}"]
        for key, result in inputs.previous.items():
            payload = handoff(result.data) or {"summary": result.summary}
            parts.append(f"Output of step '{key}' ({result.status}):\n{json.dumps(payload)[:MAX_PREVIOUS_CHARS]}")
        return "\n\n".join(parts)

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        ctx.events.log("info", f"{self.spec.name} started", step_key=inputs.step_key)
        request = CompletionRequest(
            messages=(Message("system", f"{self.instructions}\n\n{GUARD}"),
                      Message("user", self.build_prompt(ctx, inputs))),
            max_tokens=self.max_tokens,
            json_schema=self.output_schema,
            timeout_s=self.timeout_s,
        )
        trace: dict[str, Any] = {"trace_id": uuid.uuid4().hex[:16], "usage": {}, "duration_ms": 0}
        started = time.monotonic()
        try:
            completion = ctx.provider.complete(request)
            trace["usage"] = dict(completion.usage)
            fields = parse_structured(completion.text, self.output_schema)
        except ProviderError as exc:
            trace.update(duration_ms=int((time.monotonic() - started) * 1000), error_kind=exc.kind,
                         retryable=exc.retryable)
            ctx.events.log("error", f"{self.spec.name} provider error ({exc.kind}, trace {trace['trace_id']}): {exc}",
                           step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed", error=str(exc),
                              data={"trace": trace})
        except ValueError as exc:
            trace.update(duration_ms=int((time.monotonic() - started) * 1000), error_kind="invalid_output",
                         retryable=False)
            ctx.events.log("error", f"{self.spec.name} returned invalid output (trace {trace['trace_id']}): {exc}",
                           step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} returned invalid output",
                              error=f"Output validation failed: {exc}", data={"trace": trace})
        trace["duration_ms"] = int((time.monotonic() - started) * 1000)

        first = next(iter(self.output_schema))
        head = fields[first] if isinstance(fields[first], str) else "; ".join(fields[first][:2])
        label = " [SIMULATED]" if completion.simulated else ""
        ctx.events.log("info", f"{self.spec.name} finished ({completion.provider}/{completion.model}{label}, "
                               f"trace {trace['trace_id']})", step_key=inputs.step_key)
        return StepResult(
            status=StepStatus.SUCCEEDED,
            summary=head[:200] or f"{self.spec.name} completed",
            data={**fields, "provider": completion.provider, "model": completion.model,
                  "simulated": completion.simulated, "trace": trace},
            simulated=completion.simulated,
        )
