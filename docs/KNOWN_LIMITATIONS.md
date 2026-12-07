# Known limitations

What ForgeOS does **not** do today, stated plainly so the demo never over-claims. Last reviewed 2026-12-08.

## Not implemented

| Limitation | Why | What exists instead |
|---|---|---|
| Generated apps are never compiled, executed or previewed | No isolated runtime on the development machine (Windows 11 Home: no Docker/WSL/Hyper-V), and ForgeOS never runs generated code in its own processes | Static validation, AI review, human approval, ZIP export to run locally. Phase 4 contract (`forge_control/execution/remote.py`) with a fake provider is tested but not wired in |
| Users cannot define their own workflows | Workflows are built-in definitions | Built-in workflow catalog with runs, approvals, retries |
| Workflow runs cannot choose an AI provider | The runs API has no selection field | Runs use the server default (Groq) |
| Multi-agent task graph is not used by the app | Phase 5 delivered a library only | Workflows run agents sequentially; each step receives earlier step results |
| Task assignment, organization hierarchy, notifications | Need new tables (no migrations were approved) | Workspaces, roles, activity feed |
| No browser end-to-end test suite | Not built | API, unit and component tests; manual screenshots |

## AI provider limitations

* **Only Groq is active** (`FORGE_AI_ENABLED_PROVIDERS` defaults to `["groq"]`). Gemini and OpenRouter code is kept but
  disabled: they are hidden from the model menu and API requests naming them get HTTP 422.
* **Groq free tier** for `openai/gpt-oss-120b`: 30 requests/minute, 1,000/day, 8,000 tokens/minute. The adapter caps
  output at 3,000 tokens and refuses requests estimated above 7,500 tokens. A full engineering plan+patch uses ~7
  calls; an App Builder build ~2 calls.
* **Patch generation is not fully reliable:** on 2026-12-08 a Groq patch was rejected as `invalid_output` (no edit
  could be applied or the JSON did not validate). ForgeOS pauses the job safely and now records the reason; the user
  can retry. It worked on 2026-12-07.
* **App Builder output size on Groq:** the 3,000-token output cap limits app size. A small counter app (8 files)
  succeeded; a larger expense tracker with categories and a chart failed with `truncated (max_tokens reached)`. Nothing
  is saved on failure; the user can rebuild or describe a smaller app.
* **OpenRouter free models are rate-limited upstream:** all 3 real calls returned HTTP 429. Free model IDs also change
  without notice (the previously pinned Llama model was withdrawn).
* **Gemini was never called:** it requires the operator to attest that billing is off, and the configured key was not
  a Google AI Studio key.
* **No automatic fallback** between providers by design: a failed step pauses and a human chooses what to do.

## Environment limitations

* **GitHub is simulated in the demo environment** (`FORGE_GITHUB_PROVIDER=mock`): repositories `sample-service` and
  `internal-tools` are built-in samples, shown with a "Simulated (mock GitHub)" badge. A real GitHub App needs app
  credentials that are not configured.
* Development database contains test/smoke data from earlier sessions (throwaway users and workspaces).
* Not production-ready: no deployment, HTTPS setup, backups or monitoring were set up in this project phase.
