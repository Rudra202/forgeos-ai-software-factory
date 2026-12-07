# AI provider architecture

**Summary.** Agents, workflows and the App Builder depend only on one interface, `LLMProvider.complete()`
(`forge_control/providers/base.py`). Adapters implement it for a deterministic mock, Anthropic, and three
OpenAI-compatible free-tier presets (Groq, OpenRouter, Gemini). forge-api builds one **server default** provider at
startup (`build_provider`) and a **provider pool** of user-selectable free-tier providers (`ProviderPool`, restricted
by `FORGE_AI_ENABLED_PROVIDERS`). Engineering jobs and App Builder builds may name a provider/model per request.
Workflow runs always use the server default. Paid models are refused at construction. When a call fails, the step or
build fails visibly. There is **no automatic fallback** to another provider, another model or the mock at runtime.
Switching provider is a person's decision: pause, choose a provider, resume or rebuild.

Current state (details in section 10): **Groq is the only enabled provider and the only one with successful real
calls.** OpenRouter and Gemini are disabled.

## 1. Interface (`providers/base.py`)

| Type | Fields / behaviour |
|---|---|
| `Message` | `role` (`system`/`user`/`assistant`), `content` |
| `CompletionRequest` | `messages` (≥1), `max_tokens` (1–64,000, default 1,024), `temperature` (0–2), `json_mode`, `json_schema` (field → `string`/`string_list`; implies `json_mode`), `timeout_s` (>0, default 60) |
| `Completion` | `text`, `provider`, `model`, `usage` (ints), `simulated` (true only for non-model output) |
| `LLMProvider` | `name`; `complete(request) -> Completion` or raise `ProviderError` |
| `ProviderError` | `kind` (stable category) and `retryable`. Documented kinds: `auth`, `permission`, `not_found`, `rate_limit`, `timeout`, `unavailable`, `server`, `invalid_request`, `refusal`, `truncated`, `too_large`, `invalid_output`, `error`. The pool also raises `paid_blocked`. Messages never contain credentials or request content |

## 2. Adapters

| Adapter | File | Notes |
|---|---|---|
| `MockProvider` | `providers/mock.py` | Never calls a model. `simulated=True`, every text starts with `[MOCK]`; returns a schema-conforming object when `json_schema` is set. Tests can inject scripted responses |
| `AnthropicProvider` | `providers/anthropic.py` | Uses the `anthropic` SDK (optional dependency). Default model `claude-opus-5-5`; SDK retries (`max_retries` 0–5); outbound text redacted; input limit 600,000 chars; output capped by `max_output_tokens` (16,000). Available only as the server default (`FORGE_LLM_PROVIDER=anthropic`), not in the pool |
| `OpenAICompatProvider` | `providers/openai_compat.py` | Standard library only (`urllib`). Fixed HTTPS endpoint per preset (no configurable base URL) |

### OpenAI-compatible presets (`PRESETS`)

| Preset | Endpoint host | Default model | Output cap | Pre-send token budget |
|---|---|---|---|---|
| `groq` | `api.groq.com` | `openai/gpt-oss-120b` | 3,000 tokens | 7,500 (estimated input tokens + `max_tokens`) |
| `gemini` | `generativelanguage.googleapis.com` (OpenAI-compatible path) | `gemini-2.5-flash` | 4,096 tokens | none |
| `openrouter` | `openrouter.ai` | `google/gemma-4-31b-it:free` | 8,192 tokens | none |

Per request the adapter: redacts secrets in every message (`intelligence/redaction.py`); appends JSON instructions to
the system prompt when `json_schema`/`json_mode` is set (no `response_format` is sent); refuses requests over
400,000 chars (`too_large`); caps `max_tokens` at the preset cap; for Groq estimates tokens as `ceil(chars / 4) +
max_tokens` and refuses above 7,500 (`too_large`) before sending. It reads only `message.content` (never a reasoning
field), maps `finish_reason=length` to `truncated` and content-filter or refusal to `refusal`, and limits responses to
8 MiB.

### Free-model policy (`FREE_MODELS`, `check_free_model`, `PaidModelBlocked`)

| Provider | Allowed models |
|---|---|
| `groq` | `openai/gpt-oss-120b`, `openai/gpt-oss-20b` |
| `gemini` | `gemini-2.5-flash`, `gemini-2.5-flash-lite` |
| `openrouter` | any `vendor/model:free` (vendor not `openrouter`); suggested: `google/gemma-4-31b-it:free`, `google/gemma-4-26b-a4b-it:free` |

`check_free_model` raises `PaidModelBlocked` (a `ValueError`) for anything else. It runs when an adapter is
constructed, in `build_provider` (even without a key), in `ProviderPool.get`/`test_connection`, and in forge-api
settings validation (`Settings._llm_free_only` for `FORGE_LLM_PROVIDER=groq|openrouter` with `FORGE_LLM_MODEL`). The
code comment notes the limit of this check: the allowlist shows that a *model* has a free tier, not that the key's
account is unbilled.

### Transport safety

- `_NoRedirect` / `OPENER`: redirects are never followed, because `urllib` would forward the `Authorization` header to
  the new host. A 3xx is reported as `unavailable`.
- Keys live only in the adapter or pool object. `__repr__` omits them. `_status_error` replaces the key in a provider
  error message if the provider echoes it (`[REDACTED]`), and `_error_detail` redacts and truncates provider error
  text to 200 chars.

## 3. Server default provider (`build_provider`, `providers/factory.py`)

`create_app()` calls `build_provider(FORGE_LLM_PROVIDER, api_key=FORGE_LLM_API_KEY, model=FORGE_LLM_MODEL,
max_retries=FORGE_LLM_MAX_RETRIES, max_output_tokens=FORGE_LLM_MAX_OUTPUT_TOKENS)`.

| `FORGE_LLM_PROVIDER` | Result |
|---|---|
| `mock` (default) | `MockProvider`, `simulated=True` |
| `anthropic` | `AnthropicProvider`; mock with `fallback_reason` if the key is missing or the SDK is not installed |
| `groq` | `OpenAICompatProvider("groq")`; mock with `fallback_reason` if the key is missing |
| `openrouter` | Built through a one-provider `ProviderPool`, so the same live $0-pricing proof runs before the first call |
| anything else | mock with `fallback_reason` (settings validation already rejects unknown names; `gemini` is not a valid server default) |

This is the only fallback, and it happens at configuration time. The selection records `requested`, `active`,
`simulated` and `fallback_reason`, and the UI labels output as simulated. In `production` the API refuses to start if
a requested real provider fell back to the mock (`UnsafeConfiguration`). Settings validation also refuses a
`FORGE_LLM_PROVIDER` of `groq`/`gemini`/`openrouter` that is not in `FORGE_AI_ENABLED_PROVIDERS`.

## 4. Provider pool (`providers/pool.py`)

`ProviderPool(credentials, gemini_attested, max_retries, max_output_tokens)` covers `groq`, `gemini` and `openrouter`.
The mock is never offered.

| Method | Behaviour |
|---|---|
| `available()` | One `ProviderInfo` per provider: `configured` (key present), `models`, `default_model`, `free_tier` (`verified`/`attested`/`unverified`), `note` |
| `get(provider, model)` | Resolves the default model, raises `ProviderUnavailable` (no key; Gemini without attestation) or `PaidModelBlocked`. No network I/O. Cached per `(provider, model)`. Groq returns the adapter directly; Gemini and OpenRouter are wrapped in `_VerifiedProvider` |
| `_VerifiedProvider.complete` | Before delegating, `_ensure_verified` proves the model once per `(provider, model)`, re-checked after `VERIFY_TTL_S` (1 hour). A failed proof raises `ProviderError` (e.g. `paid_blocked`, `not_found`) |
| `test_connection(provider, model)` | 0 tokens: checks key/model through the provider's models endpoint; for OpenRouter also `GET /api/v1/key` and reports only the non-secret `is_free_tier` flag. Returns `ConnectionResult(ok, kind, message, latency_ms, model, free_tier)` |

Live proofs (`_prove`, models endpoint only, 10 s timeout):

- **OpenRouter**: the model must be listed with non-empty `pricing` in which `prompt`, `completion` and every other
  field are zero. Missing, non-zero or unparseable prices give `paid_blocked`.
- **Gemini**: the model must be listed by Google's models API. Pricing is not exposed, so real calls also require
  the operator setting `FORGE_GEMINI_FREE_TIER_ATTESTED=true` (no billing on the key's project).
- **Groq**: no proof before calls; the allowlist is taken from Groq's published free-tier table.
  `test_connection` confirms the key and model.

## 5. forge-api integration

| Piece | File | Role |
|---|---|---|
| Settings | `app/core/config.py` | `FORGE_LLM_PROVIDER` (`mock`/`anthropic`/`groq`/`openrouter`), `FORGE_LLM_API_KEY`, `FORGE_LLM_MODEL`, `FORGE_LLM_MAX_RETRIES` (0–5, default 2), `FORGE_LLM_MAX_OUTPUT_TOKENS` (default 16,000), `FORGE_GROQ_API_KEY`, `FORGE_GEMINI_API_KEY`, `FORGE_OPENROUTER_API_KEY`, `FORGE_GEMINI_FREE_TIER_ATTESTED` (default false), `FORGE_AI_ENABLED_PROVIDERS` (JSON list, default `["groq"]`) |
| `provider_credentials()` | `app/core/config.py` | Key per pool provider. `FORGE_LLM_API_KEY` also serves Groq/OpenRouter when that is the server default and the specific key is unset. A provider not in `FORGE_AI_ENABLED_PROVIDERS` gets **no key** |
| `EnabledPool` | `app/services/ai_providers.py` | Wraps `ProviderPool`: lists only enabled providers; `get`/`test_connection` on a disabled one raise `ProviderDisabled` (never re-routed) |
| `validate_selection` / `resolve` | `app/services/ai_providers.py` | Validates a request's `{provider, model}`: no pool → 409; disabled or unknown → 422; `ProviderUnavailable` → 409; other `ValueError` (paid model) → 422. Stores `{"provider", "model"}` |
| `GET /api/v1/ai/providers` | `app/api/routes/ai_providers.py` | Enabled providers (never keys), the server default (`mode`, `provider`, `model`), `selection_available` |
| `POST /api/v1/ai/providers/{key}/test` | same | Connection test, audited (`ai.provider_test`), 30 per user per hour |

### Per-request selection

| Feature | Where the selection is accepted | Where it is stored | Worker resolution |
|---|---|---|---|
| Engineering plan / patch / review / retry | `PlanRequest`, `PatchRequest`, `ReviewRequest`, `RetryRequest` bodies (`SelectionFields`) | `engineering_jobs.steps["_selection"]` | `EngineeringWorker._provider_for`: pool provider, else server default |
| App Builder create / change / rebuild | `AppCreate`, `ChangeRequest`, `RebuildRequest` (`_Selection`) | `app_versions.usage["selection"]` | `AppBuilderWorker._provider_for` |
| Workflow runs | not accepted (`RunCreate` has only `workflow_key`, `task`) | run records the server default name | server default |

In forge-ui the choice is made once in the global model selector (`components/GlobalModelSelector.tsx`,
`lib/aiSelection.ts`). It is stored per browser in `localStorage` (`forgeos.ai.selection.v1`, `null` = server
default) and validated against `GET /ai/providers`. Keys are never stored or shown.

## 6. Structured output (`providers/structured.py`)

- `schema_instructions(schema)` adds "Respond with exactly one JSON object ..." with the required fields (used by the
  OpenAI-compatible adapter).
- `parse_structured(text, schema)` finds the object: the whole reply, a fenced block, or the first balanced `{...}`
  in prose (`json.JSONDecoder.raw_decode`). It then requires every field with the right type, truncates strings to
  20,000 chars and lists to 100 items. Any problem raises `ValueError`, which callers report as
  `error_kind="invalid_output"`.
- Users: `PromptedAgent`, `agents/reasoning.reason()` (model reasoning traces), and the engineering patch generator.
  The App Builder has its own strict parsers (`appbuilder/generation.py`, `planning.py`, `review.py`).

## 7. Retries

| Layer | Retry behaviour |
|---|---|
| OpenAI-compatible adapter (`_send`) | Up to `max_retries` (default 2) extra attempts, only for HTTP 429, HTTP ≥500, timeouts and connection errors. Delay is `Retry-After` when present, else `0.5 × 2^attempt` s. Total waiting is capped at 10 s (`MAX_TOTAL_RETRY_WAIT_S`); beyond that a rate limit fails as `rate_limit` ("retry in N s") |
| Anthropic adapter | SDK retries with exponential backoff, `max_retries` 0–5 |
| Workflow engine | `StepDef.max_retries` (0–3) re-runs a FAILED step (only `feature_development.implementation` sets 1) |
| App Builder | No retry beyond the adapter's own; a failed build can be rebuilt by a person |
| Engineering jobs | No automatic retry; a person retries (max `FORGE_ENGINEERING_MAX_JOB_ATTEMPTS`, default 3) |

## 8. Failure handling

| Caller | On `ProviderError` or invalid output |
|---|---|
| `PromptedAgent` | Step FAILED with `data["trace"]` (`error_kind`, `retryable`) |
| `with_reasoning` (model_reasoning agents with `use_llm`) | Step FAILED with `data["reasoning"]` (`status="failed"`, `error_kind`); never reported as success; no deterministic-only fallback while AI is enabled |
| Patch generator | `GenerationFailed` → step FAILED with `trace` |
| `EngineeringWorker` | The first step failing with an `error_kind` pauses the job: `failed`, stage `awaiting_provider`, resumable checkpoint (see [WORKFLOW_ARCHITECTURE.md](WORKFLOW_ARCHITECTURE.md#4-checkpoint-and-resume)) |
| App Builder (`run_app_agent`) | Understand/plan/generate/ready failures fail the version with `AI provider error (<kind>): ...` plus a hint (`PROVIDER_HINTS`). Review and improve failures are non-fatal and visible (warning event, limitation recorded). A provider that returns `simulated` output is refused (`invalid_output`) |
| `RunDispatcher` | Step FAILED; the run fails if `on_error="fail"`; a person may retry the run |

`ProviderSelection` in production refuses mock fallback at startup; at runtime nothing substitutes mock text for a
failed real call (`factory.py` docstring).

## 9. Switching provider (no automatic fallback)

```mermaid
sequenceDiagram
    participant U as User (UI)
    participant API as forge-api
    participant W as Worker
    participant P as Selected provider
    U->>API: request (optional {provider, model})
    API->>API: validate_selection (enabled? configured? free?)
    API->>W: queue job / version
    W->>P: complete()
    P-->>W: ProviderError (e.g. rate_limit)
    W->>API: Engineering: job failed, stage awaiting_provider, checkpoint / App Builder: version failed
    U->>API: Engineering: POST .../jobs/{id}/retry {provider, model} / App Builder: POST .../versions/{v}/rebuild {provider, model}
    API->>W: re-queue
    W->>W: Engineering: resume at failed step / App Builder: new version, full pipeline
```

- **Engineering**: retry the paused job with another selection (or none = server default). With a valid checkpoint
  the worker resumes at the failed step; completed steps are kept.
- **App Builder**: rebuild the failed or cancelled latest version as a new version (`services/appbuilder.py:
  rebuild`). The whole pipeline runs again; there is no step-level resume.
- **Workflow runs**: no provider switch; retry re-runs with the server default.
- Nothing in the code chooses another provider by itself. Disabled providers are refused, never re-routed
  (`EnabledPool`).

## 10. Provider status

Status is based on the configuration default in code and on recorded manual verification. It is not re-checked by
this document.

| Provider | Enabled (`FORGE_AI_ENABLED_PROVIDERS` default) | Verified result |
|---|---|---|
| **Groq** (`openai/gpt-oss-120b`) | **Enabled** (the only default) | Real calls succeeded: an engineering plan + patch run, an App Builder build (status `succeeded`, 8 files, 2 model calls), plus text and JSON calls |
| **OpenRouter** (`google/gemma-4-31b-it:free`) | **Disabled** | Key authenticated; $0 pricing verified for `google/gemma-4-31b-it:free`; 3 real calls all returned HTTP 429 (rate limited). **No successful generation** |
| **Gemini** | **Disabled** | **Never called.** Blocked by the missing billing-off attestation (`FORGE_GEMINI_FREE_TIER_ATTESTED`), and the key is not in AI Studio format |
| Anthropic | not part of the pool | Server default option only; no verified real call is recorded here |
| Mock | default `FORGE_LLM_PROVIDER` | Deterministic, labelled `[MOCK]` / `simulated` |

### Rate limits (Groq free tier)

Groq's published free-tier limits for `openai/gpt-oss-120b` are **30 requests/minute, 1,000 requests/day and 8,000
tokens/minute**. ForgeOS does not track or enforce these quotas. It shapes requests to fit them:

- the Groq adapter caps output at **3,000 tokens** per request (the code comment notes that `max_tokens` counts
  against the 8K TPM limit);
- it refuses, before sending, any request estimated above **7,500 tokens** (input chars / 4 + `max_tokens`) with
  `too_large`;
- 429 answers are retried within the 10 s wait budget, then reported as `rate_limit`.

Practical effects: every caller's `max_tokens` (16,000 for prompted agents, 4,000 for reasoning) is reduced to 3,000
on Groq, so long structured answers can come back `truncated`. Large prompts (for example App Builder modifications
or reviews that send whole files) can be refused as `too_large`. Several steps in quick succession can hit the
per-minute token limit. The App Builder hints suggest a smaller prompt or `FORGE_APP_BUILDER_AI_REVIEW=false`.

## Related docs

- [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md): which agents call the provider and how
- [WORKFLOW_ARCHITECTURE.md](WORKFLOW_ARCHITECTURE.md): pause, checkpoint and resume
- [APP_BUILDER.md](APP_BUILDER.md): App Builder provider use and rebuild
- [extending.md](extending.md): adding an AI provider
- [security.md](security.md): secrets handling
