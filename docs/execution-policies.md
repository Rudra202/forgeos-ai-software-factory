# Execution policies

Each project has one execution policy. Without one, the default applies (`version 0`). A policy defines what a **validated sandbox** may run for that project. It is the only source of commands. Because no validated sandbox exists today (BLOCKED), policies currently decide nothing at run time, but they are validated, versioned and audited now.

`GET /api/v1/projects/{id}/execution-policy` (viewer) · `PUT …` (**owner only**, with `expected_version`)

| Field | Default | Allowed |
|---|---|---|
| `commands` | `["pytest"]` | Keys of `COMMAND_TEMPLATES` only: `pytest`, `unittest`, `node_test`, `vitest`, `go_test`, `cargo_test`. Each maps to a fixed argument vector (never a shell string) |
| `limits.timeout_s` | 300 | 1–1800 |
| `limits.memory_mb` | 1024 | 64–8192 |
| `limits.cpus` | 1.0 | 0.1–4 |
| `limits.pids` | 256 | 16–4096 |
| `disk_mb` | 512 | 16–8192. Also caps the materialized working copy |
| `max_log_bytes` | 256 KiB | 4 KiB–4 MiB per job. Lines are capped at 4 000 characters and marked; logs past the budget are cut with a marker |
| `network` | `"none"` | `"none"` only (the API rejects other values; the database checks it too) |
| `env` | `CI, PYTHONDONTWRITEBYTECODE, LANG, TZ` | Names from `ENV_ALLOWLIST` only. **Values are fixed by ForgeOS**, never copied from the host |
| `dependencies.install` | false | false only, until a validated sandbox with a restricted mirror exists (database check) |
| `dependencies.allow_install_scripts` | false | false only. Package install hooks are never trusted |
| `dependencies.require_lockfile` | true | Informational for a future mirror |
| `dependencies.registries` | `[]` | https URLs (at most 10), for a future restricted mirror; unused while installation is off |

## Rules

- **No other source of commands.**
  - Model output and repository files (README, Makefile, package.json scripts, CI configs) are never executed or used to choose commands.
  - `POST …/executions` accepts only a template key that the project's policy enables; anything else gets 422.
- **Captured per job.** Each job keeps the policy in force when it was requested. Later edits don't change running or queued jobs.
- **Test selection.** Test files come from ForgeOS test discovery over validated working-copy paths, never from free text.

## Dependency and network design (for a future validated sandbox)

| Concern | Design |
|---|---|
| Network | None during test runs (`--network none`). Optional controlled egress would be a per-registry allowlist via a proxy. It doesn't exist and can't be enabled |
| Installation | A separate mirror job resolves lockfiles from allowlisted registries into a content-addressed cache with install scripts disabled (`npm ci --ignore-scripts`, `pip install --no-deps --only-binary :all:` from the lockfile). The test sandbox mounts the cache read-only |
| Lockfiles | Required. Their absence is already reported by the Phase 5 Dependency Analyst |
| Cache isolation | A per-project cache key (project plus lockfile hash). No cache shared across workspaces |

Until all of that exists and is validated, installation stays disabled. This is enforced in `DependencyPolicy`, the API and the database.
