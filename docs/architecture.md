# ForgeOS architecture

## Shape: modular monolith

Three modules with strict responsibilities and one-way dependencies. No microservices.

```
 Browser ──HTTP (same origin)──▶ forge-ui (Next.js) ──/api/* rewrite──▶ forge-api (FastAPI)
                                                                            │ imports
                                                                            ▼
                                                                   forge_control (pure Python)
```

- **forge-ui** renders. It never holds credentials and never makes access decisions.
- **forge-api** authenticates, authorizes (workspace membership), persists, integrates (GitHub),
  audits, and then calls forge-control with an `ExecutionContext` built from server-side adapters.
- **forge-control** orchestrates agents and workflows against abstract ports. It has no notion of
  users, sessions, HTTP or SQL.

## Ports and adapters

forge-control defines Protocols; forge-api implements them:

| Port (forge_control) | Adapter (forge-api, later phases) |
|---|---|
| `RepoReader` | GitHub-API-backed reader with size/count caps |
| `EventSink` | Writes `run_logs` rows |
| `LLMProvider` | Mock / Anthropic / OpenAI-compatible, keys from settings |
| `DecisionEngine` | Mock / rule-based / JEV adapter |
| `ExecutionRunner` | Disabled / Static / Docker (unvalidated) |

## Extension points

All are strict keyed registries (`forge_control.registry.Registry`): agents, tools, workflows,
and (Phase 3) providers and decision engines. Duplicate keys are rejected unless `replace=True`.

## Request flow (target, Phase 4)

1. UI `POST /api/v1/projects/{id}/runs` → API checks session + membership → creates `workflow_runs` row.
2. API builds `ExecutionContext` (repo reader, event sink, provider, decisions, tools, runner).
3. forge-control engine runs steps; pauses at `requires_approval` steps.
4. Member approves → API applies change set to a new branch via GitHub API → audit log.

## Boundary enforcement

`scripts/check_boundaries.py` (run in tests and CI) statically rejects forbidden imports in
forge-control.
