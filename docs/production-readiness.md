# Production-readiness gap analysis (after Phase 7)

ForgeOS is a working proof of concept with strong isolation, integrity and honesty controls. It isn't production-ready. Each gap below is an assessment; nothing here has been deployed.

| Area | Today | Gap | Suggested next step |
|---|---|---|---|
| Worker architecture | Threads inside the single API process (runs, ingestion, analysis, engineering, execution); database-queue claims with `SKIP LOCKED`; startup recovery | Multiple API processes or hosts would each recover and could interfere; no worker heartbeat or leases | Separate worker service with leases (`locked_until`, heartbeat) and recovery by lease expiry instead of "running at startup" |
| Persistent queue | PostgreSQL tables per job type | Adequate at small scale; no priorities or dead-letter handling | Keep PostgreSQL, add leases, priorities and a dead-letter status. No broker needed yet |
| Sandbox runtime | None. Execution BLOCKED; provider interface, policies and orchestration exist | No isolation runtime on the dev host; Docker provider not implemented | Dedicated Linux execution host with rootless containers or microVMs; implement and self-test a provider ([sandbox-architecture.md](sandbox-architecture.md)) |
| GitHub | App integration built and tested with the mock provider and mocked transport | **Live GitHub unverified** (no credentials) | Create a GitHub App (with approval), run `scripts/github_readiness.py`, then a live ingestion test |
| LLM provider | Anthropic adapter plus labelled mock; AI features opt-in | **No real model has been called** (no API key) | Configure `FORGE_LLM_API_KEY`, run an evaluation of AI patch quality, keep placeholders as the fallback |
| JEV | Adapter shell; rules engine answers | No API documentation; not implemented | Needs JEV API docs |
| Monitoring | Health and status endpoints, correlation IDs, audit log | No metrics, tracing or alerting; log format not configured for request IDs by default | Structured JSON logs, Prometheus metrics (queue depth, job latency, failures), alerts on stuck jobs and worker death |
| Backups and recovery | Manual `pg_dump` runbook (`docs/operations.md`); dump verified 2026-12-06 | No schedule, no PITR, restore not drilled | Scheduled `pg_dump` or PITR; restore drill; document RPO and RTO |
| Rate limiting | Database-backed per-user limits for heavy actions; in-process login limiter | Login limiter resets on restart and isn't shared | Move login limits to the database or Redis when multi-process |
| Secrets management | `.env` (git-ignored); AES-GCM for GitHub tokens with key IDs; production refuses unsafe settings | No secret manager; key rotation is manual | Secret manager (Vault, cloud KMS), automated rotation runbook |
| Deployment architecture | Local dev scripts; Next.js proxy to the API | No containers, TLS termination config, reverse proxy hardening or infrastructure-as-code | TLS-terminating proxy with `FORGE_TRUSTED_PROXIES`, containerized API and UI, a separate execution host. Single region is fine |
| Operational runbooks | Recovery tables in `docs/operations.md` and `docs/execution-operations.md`; retention scripts | No on-call, incident or upgrade runbooks | Write runbooks for upgrade/migrate, restore, key rotation, stuck jobs, GitHub outage |
| Separation of duties | Editors can approve and apply their own patches | No two-person rule | Optional policy: approver ≠ author, and applier ≠ approver |
| Applying beyond ForgeOS | Working copies stay in ForgeOS | No export, branch or PR | A future, separately approved phase: push a branch through a write-scoped GitHub permission after re-verification |

## Completion estimate (judgment, not measurement)

| Capability | Estimate |
|---|---|
| Platform core (auth, tenancy, CSRF, sessions, audit) | ~85% |
| Repository ingestion and intelligence | ~80% (live GitHub unverified) |
| Engineering workflow (plan → patch → review → approval) | ~75% |
| Patch application and rollback (working copy) | ~80% |
| Sandboxed execution | ~25% (architecture, policy and orchestration only; runtime BLOCKED) |
| Code generation quality | ~20% (real Groq generation verified on small tasks on 2026-12-07; one `invalid_output` seen on 2026-12-08; see TESTING_REPORT.md) |
| Production operations | ~30% |
| **Overall toward a controlled software factory** | **~60%** |
