# Testing report

Snapshot of the automated and live verification of ForgeOS as of 2026-12-08. Every number below comes from a run the
lead engineer performed; nothing is extrapolated. "Mocked/scripted model" means the test drives the real API and a
real PostgreSQL test database, but the AI provider is a deterministic stand-in.

## Suites and results

| Suite | Command (from repo root) | Last result | What it covers |
|---|---|---|---|
| forge-api (backend) | `.venv\Scripts\python.exe -m pytest forge-api/tests -q` | **551 passed, 1 setup error** on the last full run (2026-12-07 23:09–23:24, 14 m 56 s); the errored test (`test_tenancy.py`) passed **13/13** on a solo rerun | HTTP API through FastAPI's TestClient against a real PostgreSQL test DB (`forgeos_test`), scripted model providers |
| forge-api, after Groq-only + F2 changes | 6 affected files (engineering, resume, reasoning, providers, enablement, config) | **103 passed** (2026-12-08) | Provider enablement, engineering pause/resume, kept failure detail |
| forge-control (engine) | `.venv\Scripts\python.exe -m pytest forge-control/tests -q` | **639 passed** | Agents, workflows engine, providers (adapters, pool, free-tier rules), App Builder engine, task graph (50), remote-execution contract (57) |
| forge-ui unit/component | `cd forge-ui; npx vitest run` | **372/372 passed** (32 files) | Components, pages (static render), API client, selection persistence |
| TypeScript | `cd forge-ui; npx tsc --noEmit -p .` | **0 errors** | Type safety of the UI |
| Production build | `cd forge-ui; npx next build` | **Passed** | The UI compiles for production |
| Module boundaries | `.venv\Scripts\python.exe scripts/check_boundaries.py` | **OK** | forge-control never imports forge-api, etc. |

The setup error was caused by the lead running a second test process against the same test database at the same time
(PostgreSQL ran out of connection slots: "remaining connection slots are reserved for roles with the SUPERUSER
attribute"). It is an operator error, not a product defect. Rule: only one forge-api pytest run at a time.

## Live (real model) verification

| Date/time | Provider / model | What ran | Result |
|---|---|---|---|
| 2026-12-07 17:56 | Groq `openai/gpt-oss-120b` | Engineering plan → patch (test DB) | Plan and patch **completed**, 7 real calls, task reached `awaiting_approval` |
| 2026-12-07 18:27 | Groq `openai/gpt-oss-120b` | App Builder generation (test DB) | Version **succeeded**, 8 files, 2 model calls |
| 2026-12-07 ~23:50 | Groq `openai/gpt-oss-120b` | One text + one JSON call | `FORGEOS OK` (79 in / 78 out tokens); JSON parsed `{"language":"TypeScript","file_count":"3","risks":[]}` |
| 2026-12-07 ~23:50 | OpenRouter `google/gemma-4-31b-it:free` | Text + JSON + switch-resume | **3× HTTP 429 rate limit**, no successful generation (key authenticated; $0 pricing verified) |
| 2026-12-08 ~00:00 | Groq → OpenRouter switch (test DB) | Patch job | Groq patch output rejected (`invalid_output`); retry routed to OpenRouter correctly; OpenRouter 429 → paused again, state kept; 0 patches applied |
| — | Gemini | — | Never called (no billing-off attestation) |

## Bugs found and fixed during stabilization

| Bug | Root cause | Fix | Evidence |
|---|---|---|---|
| Flaky `test_urllib_transports_do_not_follow_redirects_or_forward_the_key` (~1 in 6 runs) | The test's fake server answered a POST with 302 without reading the 2-byte body; on Windows closing a socket with unread input sends RST → `WinError 10053` while the client reads the status line | Test-only: the fake handler reads the body first. Security assertion unchanged | 0 failures in 30 consecutive runs (was ~1/6) |
| Paused engineering job lost *why* the model output was rejected | Only `error_kind` was stored in the pause event; a retry overwrote the step's message | Checkpoint and `job_paused` event keep the bounded error text; the "no applicable edit" error lists up to 3 fixed rejection reasons (never model text or code) | New test `test_paused_job_keeps_why_the_model_output_was_rejected` |
| OpenRouter unusable | Pinned model `meta-llama/llama-3.3-70b-instruct:free` was withdrawn by OpenRouter | Pinned `google/gemma-4-31b-it:free` (live-verified $0) | Zero-token connection test OK |

## Open test gaps

* No browser end-to-end tests (no Playwright/Cypress suite). Browser evidence is from manual headless screenshots of
  Dashboard, Agents, Workflows and App Builder at 1440/1024/768/375 px.
* Team/Activity UI and role changes: API + component tests only, not browser-verified.
* The Groq patch `invalid_output` seen once on 2026-12-08 has not been reproduced (needs an approved real run).
