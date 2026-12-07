# Instructor demo guide (5–10 minutes)

A scripted demonstration that uses only verified functionality, with the expected result of every step and a fallback
when the AI provider is unavailable. Read [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) before presenting.

## Before the demo (checklist)

| # | Check | How | Expected |
|---|---|---|---|
| 1 | API healthy | open `http://127.0.0.1:8000/api/v1/health` | `{"status":"ok", ..., "database":"ok"}` |
| 2 | UI up | open `http://localhost:3000` | Sign-in page |
| 3 | Demo account | sign in with the account prepared for the demo | Dashboard loads |
| 4 | Model menu | header "Model" menu | Only **Groq · openai/gpt-oss-120b** (Gemini/OpenRouter are disabled) |
| 5 | Groq budget | no heavy use in the previous minute | Free tier: 30 req/min, 8K tokens/min |
| 6 | Fallback material | an App Builder app with a succeeded version and the recorded engineering run (see Fallback) | Available |
| 7 | Rehearsal | run the full script once the day before (needs approval for real Groq calls) | All steps pass |

Real AI steps (marked **[AI]**) make Groq free-tier calls: engineering plan+patch ≈ 7 calls, App Builder build ≈ 2.

## Script

| Time | Step | What you do | What happens internally | Expected result |
|---|---|---|---|---|
| 0:00 | 1. Introduce | "ForgeOS is an AI-assisted software engineering platform: agents analyse a repository, plan and propose changes, and generate apps — and a human approves every change." | — | — |
| 0:45 | 2. Dashboard | Open **Dashboard** | `GET /api/v1/runs`, `/agents/activity`, `/workspaces` | Metric strip (active runs, recent failures, workspaces), recent activity |
| 1:15 | 3. Workspace & project | Open a workspace → **Create project** | `POST /workspaces/{id}/projects`; audit `project.create` | Project page opens; you are owner |
| 1:45 | 4. Repository | Project → **Connect GitHub** → **Link repository** `sample-service` → request snapshot | Mock GitHub provider; ingestion worker stores files | Snapshot **completed**, badge **"Simulated (mock GitHub)"** — say it is a built-in sample repository |
| 2:30 | 5. Agent catalog | Open **Agents** → an agent (e.g. Security Auditor) | `GET /api/v1/agents` (catalog) | Agent card shows its AI mode; detail page shows "Runs with: Groq …" |
| 3:00 | 6. Engineering **[AI]** | Project → **New task** (e.g. "Add input validation to the orders service") → **Generate plan** → review → **Propose patch** | Engineering worker runs the plan workflow, then the patch workflow (patch → code review → security audit → validation) on Groq | Plan with file changes; patch with diff, review findings, security audit; task **Awaiting approval** |
| 5:00 | 7. Human approval | Show the diff and findings → **Approve** (or Reject with a comment) | `POST /engineering-tasks/{id}/approve` or `/reject`; audit record | Decision recorded; nothing is applied automatically |
| 5:45 | 8. App Builder **[AI]** | **App Builder** → describe a SMALL app, e.g. "A counter app with increment, decrement and reset buttons" → build. Keep it small: Groq output is capped at 3,000 tokens and a larger app (an expense tracker with charts) was truncated in testing | App Builder worker: understand → plan → generate → static review | New version **succeeded** with files (≈8) |
| 7:00 | 9. Review & validation | Open **Generated code**, **Changes**, **Review** tabs; approve the version | Static inspection + review findings; approval stored | Approval badge "Approved" |
| 7:45 | 10. History & restore | **Versions** → compare two versions → restore an older one | Restore creates a NEW version (history is never rewritten) | New version "restore" appears |
| 8:30 | 11. ZIP export | the download (ZIP) button on the version ("Download v<n> as a ZIP") | `GET /projects/{id}/app/versions/{n}/download` builds the archive in memory | `<app>-v<n>.zip` downloads |
| 9:00 | 12. Team & activity | Workspace → **Activity**; Members → change a role | `GET /workspaces/{id}/activity`; `PATCH .../members/{id}` (owner only) | Feed shows the actions above; role changes (needs prior browser check) |
| 9:30 | 13. Limitations | "Generated apps are validated and exported, but ForgeOS does not compile, run or preview them yet; that requires an isolated sandbox (designed, not deployed)." | — | — |

## Fallback (AI provider unavailable or rate-limited)

* **Engineering:** if a step fails, ForgeOS pauses the job and shows *why* (this itself demonstrates safe failure
  handling: no silent fallback, nothing applied). Then show an existing task/plan, or present the recorded real run
  from 2026-12-07 17:56 (plan + patch completed on Groq, 7 calls) from [TESTING_REPORT.md](TESTING_REPORT.md).
* **App Builder:** open an existing app with a **succeeded** version (the development database holds 23) and continue
  from step 9 — review, approval, history, restore and ZIP need no AI call.
* **Rate limit (HTTP 429):** wait 60 seconds (Groq per-minute limit) and press Retry.

## What not to do during the demo

* Do not select or mention Gemini/OpenRouter as working (they are disabled; never successfully generated).
* Do not claim compilation, execution or live preview.
* Do not present the simulated repository as a real GitHub repository.
