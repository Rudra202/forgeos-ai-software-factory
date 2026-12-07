# Instructor Q&A preparation

Likely questions with answers grounded in the code and test evidence. Where the honest answer is "not yet", it says so.

## Concept

**Q: What is ForgeOS?**
An AI-assisted software engineering platform. It connects to a repository, analyses it, lets agents plan and propose
code changes, reviews them (code review + security audit), and generates small applications — with a human approving
every change. Built as a modular monolith: Next.js UI → FastAPI API → `forge-control` engine → PostgreSQL + AI providers.

**Q: What problem does it solve?**
It turns "ask an AI for code" into an auditable workflow: every AI step is recorded (provider, model, tokens, trace),
validated, reviewed and approved by a person, with tenant isolation and an audit log.

**Q: What is an agent here?**
A Python class registered in the agent registry with a key, inputs, outputs and an AI mode. A workflow runs agents as
ordered steps; each step receives the earlier steps' results. See [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md).

**Q: Do agents talk to each other?**
Not directly. Coordination is sequential hand-off inside a workflow (step results passed forward). A dependency-aware
task graph exists as a tested library (Phase 5) but is not wired into the app.

## AI

**Q: Which AI model do you use?**
Groq's free tier, `openai/gpt-oss-120b`. The provider layer also has Gemini and OpenRouter adapters, currently disabled.

**Q: How do you stop paid usage?**
Free-model allowlists in code (`check_free_model`), OpenRouter's live $0-pricing proof before first use, a Gemini
billing-off attestation gate, per-request token caps, and disabled providers never receive their keys.

**Q: What if the model returns garbage?**
Responses must parse into a fixed JSON schema; patch edits must match the file exactly once; invalid output fails the
step with `invalid_output`, the job pauses with the reason recorded, and a human can retry. Nothing is applied
automatically. (This happened once in testing on 2026-12-08 and was handled exactly this way.)

**Q: Is there automatic fallback to another provider?**
No, by design — switching is an explicit human choice, and only the failed step re-runs.

**Q: How do you keep API keys safe?**
Keys live only in the local `.env` (pydantic `SecretStr`), are passed straight into the provider pool, are never
returned by the API or logged, and adapters refuse HTTP redirects so a key cannot be forwarded to another host.

## Security

**Q: How is authentication done?** Session cookies with server-side sessions, CSRF header on every mutation, login
rate limiting. See [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md).

**Q: How is one team's data kept from another's?** Every query is scoped by workspace membership; non-members get 404;
tests cover cross-workspace access, viewer restrictions and the activity feed.

**Q: Can generated code harm the server?** ForgeOS never executes generated code. It validates, reviews and exports it.

## Limitations (be direct)

**Q: Can it run the app it generates?** Not yet. Compilation, execution and live preview are not implemented; they need
an isolated sandbox. The contract is designed and tested with a fake provider (Phase 4).

**Q: Is the GitHub repository real?** In this demo environment it is a simulated repository (mock GitHub), labelled
as such in the UI. A real GitHub App integration exists in code but needs credentials that are not configured.

**Q: Is it production-ready?** No. It is a working prototype with ~1,560 automated tests (forge-api ~552, forge-control
639, UI 372) and a security model, but no deployment, monitoring or real sandbox.

## Engineering process

**Q: How did you test it?** pytest against a real PostgreSQL test database, vitest for the UI, TypeScript checks,
production build, plus a small number of approved real-model runs. See [TESTING_REPORT.md](TESTING_REPORT.md).

**Q: What was the hardest bug?** Example: a test failing 1 in 6 runs only on Windows — a fake HTTP server replied to a
POST without reading its body, so Windows reset the socket (`WinError 10053`). Fixed by consuming the body; 0/30
failures afterwards.
