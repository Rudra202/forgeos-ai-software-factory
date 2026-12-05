"""Shared base for agents whose work is one structured prompt to the configured ``LLMProvider``.

Provider-independent: the agent only sees ``ctx.provider``. Each agent declares an ``output_schema``;
the reply is parsed and validated against it, and the validated fields become ``StepResult.data`` for
later steps. With the mock provider the result is marked ``simulated=True`` and the UI labels it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import ClassVar

from forge_control.agents.base import Agent
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.providers.base import CompletionRequest, FieldType, Message, ProviderError
from forge_control.providers.structured import parse_structured

MAX_PREVIOUS_CHARS = 4_000
_META_KEYS = ("provider", "model", "simulated")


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
            payload = {k: v for k, v in result.data.items() if k not in _META_KEYS} or {"summary": result.summary}
            parts.append(f"Output of step '{key}' ({result.status}):\n{json.dumps(payload)[:MAX_PREVIOUS_CHARS]}")
        return "\n\n".join(parts)

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        ctx.events.log("info", f"{self.spec.name} started", step_key=inputs.step_key)
        request = CompletionRequest(
            messages=(Message("system", self.instructions), Message("user", self.build_prompt(ctx, inputs))),
            max_tokens=self.max_tokens,
            json_schema=self.output_schema,
            timeout_s=self.timeout_s,
        )
        try:
            completion = ctx.provider.complete(request)
            fields = parse_structured(completion.text, self.output_schema)
        except ProviderError as exc:
            ctx.events.log("error", f"{self.spec.name} provider error: {exc}", step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed", error=str(exc))
        except ValueError as exc:
            ctx.events.log("error", f"{self.spec.name} returned invalid output: {exc}", step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} returned invalid output",
                              error=f"Output validation failed: {exc}")

        first = next(iter(self.output_schema))
        head = fields[first] if isinstance(fields[first], str) else "; ".join(fields[first][:2])
        ctx.events.log("info", f"{self.spec.name} finished ({completion.provider})", step_key=inputs.step_key)
        return StepResult(
            status=StepStatus.SUCCEEDED,
            summary=head[:200] or f"{self.spec.name} completed",
            data={**fields, "provider": completion.provider, "model": completion.model,
                  "simulated": completion.simulated},
            simulated=completion.simulated,
        )
