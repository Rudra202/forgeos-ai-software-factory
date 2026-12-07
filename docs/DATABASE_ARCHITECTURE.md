# Database architecture

ForgeOS keeps all state in one **PostgreSQL** database. `forge-api` maps the 44 tables with **SQLAlchemy 2.x ORM**
models (`forge-api/app/models/`), and **Alembic** migrations `0001`–`0012` (`forge-api/migrations/versions/`) create
them. Every row of tenant data hangs off a **workspace**, directly or through a **project**. The API reaches that data
only through the caller's `workspace_members` row. This document lists each table with its important columns, keys
and constraints, grouped by domain. It also explains how tenant isolation works.

> This document was written from the models and migrations only. Column lists are not exhaustive: timestamps and
> bookkeeping columns are mentioned only when they matter. The model files are the source of truth.

---

## 1. Technology and connection

| Aspect | Implementation |
|---|---|
| Database | PostgreSQL. Uses PostgreSQL-specific features: `JSONB`, partial unique indexes (`postgresql_where`), regex `CHECK` (`commit_sha ~ '^[0-9a-f]{40}$'`), `pg_advisory_xact_lock`. |
| ORM | SQLAlchemy declarative models (`app/models/base.py` `Base`). Primary keys are `uuid.uuid4` UUIDs, or `BIGINT IDENTITY` for high-volume append-only rows (logs, events, files, findings). |
| Naming convention | `app/models/base.py` sets deterministic constraint names: `ix_%(column_0_label)s`, `uq_%(table)s_%(col)s`, `ck_%(table)s_%(name)s`, `fk_%(table)s_%(col)s_%(referred_table)s`, `pk_%(table)s`. |
| Async runtime engine | `app/core/db.py`: `create_async_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)`. One `AsyncSession` per request (`get_db`). Services commit explicitly, and an exception rolls the transaction back. With no database configured, `get_db` answers `503 Database is not configured`. |
| Sync worker engine | `app/main.py`: the background workers (runs, ingestion, analysis, engineering, execution, App Builder) are threads. They share a separate synchronous engine on the same URL (`pool_size = run_workers + 1`, `max_overflow=2`). |
| Migrations | `forge-api/migrations/env.py` takes its URL from `config.attributes["url"]` (the test suite uses this) or else `Settings().database_url`. It runs synchronously with `compare_type=True`. |
| Concurrency helpers | `app/core/locks.py`: transaction-scoped advisory locks `REGISTRATION`, `MEMBER_LOOKUP`, `RUN_ADMISSION`, `SCHEDULER`. Row locks (`SELECT … FOR UPDATE`) are always taken in the order project → run/task, and advisory locks come last. |

### Connection settings (names only)

Settings are read from `FORGE_*` environment variables or the repo-root `.env` (`app/core/config.py`):

| Setting | Purpose |
|---|---|
| `FORGE_DATABASE_URL` (`SecretStr`) | Runtime and migration database URL. `production_problems()` requires it in production. |
| `FORGE_TEST_DATABASE_URL` (`SecretStr`) | Used only by the test suite. Must point at a database whose name ends in `_test`. |
| `FORGE_SNAPSHOT_RETENTION_KEEP`, `FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS` | Optional snapshot retention (0 = disabled). |
| `FORGE_WORKING_COPY_RETENTION_DAYS`, `FORGE_EXECUTION_LOG_RETENTION_DAYS` | Retention for `scripts/working_copy_retention.py` (0 disables working-copy retention). |

---

## 2. Migration history

| Revision | File | What it adds |
|---|---|---|
| 0001 | `0001_initial_schema.py` | `users`, `user_sessions`, `workspaces`, `workspace_members`, `projects`, `audit_logs` |
| 0002 | `0002_workflow_runs.py` | `workflow_runs`, `step_runs`, `run_events`, `approvals` |
| 0003 | `0003_step_inputs_retry_metadata.py` | `step_runs.input`, `workflow_runs.retry_count`, `workflow_runs.last_retried_at` |
| 0004 | `0004_run_paging_indexes.py` | `ix_workflow_runs_project_id_created_at_id`, `ix_run_events_run_id_id` |
| 0005 | `0005_audit_attempt_index.py` | `ix_audit_logs_action_created_at` (for attempt limits) |
| 0006 | `0006_github_repository_snapshots.py` | `github_connections`, `github_oauth_states`, `github_installation_tokens`, `project_repositories`, `repository_snapshots`, `snapshot_files` |
| 0007 | `0007_relink_tree_index_webhooks.py` | `github_webhook_deliveries`, `snapshot_directories`; `project_repositories.auto_ingest/unlinked_at/unlinked_by`; replaces the unique `project_id` with partial unique index `ux_project_repositories_active_project`; `snapshot_files.parent` (backfilled) |
| 0008 | `0008_repository_intelligence.py` | `repository_analyses`, `analysis_findings`, `analysis_evidence` |
| 0009 | `0009_engineering_execution.py` | `engineering_tasks`, `engineering_task_events`, `engineering_jobs`, `task_plan_versions`, `task_requirements`, `implementation_steps`, `proposed_patches`, `patch_files`, `patch_review_findings`, `patch_validation_results`, `approval_records` |
| 0010 | `0010_secure_execution.py` | `execution_environments`, `execution_policies`, `working_copies`, `working_copy_files`, `patch_applications`, `applied_files`, `rollback_records`, `execution_jobs`, `execution_logs` |
| 0011 | `0011_app_builder.py` | `app_versions` |
| 0012 | `0012_app_builder_agent.py` | Agent columns on `app_versions` (`source_version`, `stage`, `progress`, `requirements`, `plan`, `inspection`, `review`, `improved`, `model_calls`, `cancel_requested`), the `cancelled` status, `ck_app_versions_progress_range`, and the tables `app_build_events` and `app_previews` |

The migration docstrings call every migration after 0001 additive. On downgrade, 0007 refuses while any project has
more than one repository row, and 0012 turns `cancelled` versions into `failed` before it restores the old check.

---

## 3. Tables by domain

Notation: **PK** primary key, **FK** foreign key (with `ON DELETE` behaviour), **UQ** unique, **CK** check constraint,
**IX** index.

### 3.1 Users, sessions, authentication (`models/identity.py`, 0001)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `users` | `id` UUID, `email` (≤254, stored lower-cased and stripped), `display_name` (≤100), `password_hash` (Argon2id, never serialised), `is_active` (default true), `created_at` | PK `id`; UQ `uq_users_email` |
| `user_sessions` | `id`, `user_id`, `token_hash` (SHA-256 hex of the cookie token; the raw token is never stored), `expires_at`, `last_seen_at`, `revoked_at`, `ip` (≤45), `user_agent` (≤255) | FK `user_id → users.id` CASCADE; UQ `uq_user_sessions_token_hash`; IX `user_id` |

### 3.2 Workspaces, members, projects (`models/tenancy.py`, 0001)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `workspaces` | `id`, `name` (≤100), `description` (≤500), `owner_id`, `created_at`, `updated_at` | FK `owner_id → users.id` **RESTRICT**; IX `owner_id` |
| `workspace_members` | `workspace_id`, `user_id`, `role` | Composite PK (`workspace_id`, `user_id`); FK both CASCADE; **CK `role IN ('owner','editor','viewer')`**; IX `user_id` |
| `projects` | `id`, `workspace_id`, `name` (≤100), `description` (≤2000), `status`, `created_by` | FK `workspace_id` CASCADE, `created_by → users` SET NULL; **UQ (`workspace_id`, `name`)**; **CK `status IN ('active','archived')`**; IX `workspace_id` |

`ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}` (`models/tenancy.py`) orders the roles in every authorization
check.

### 3.3 Audit log (`models/audit.py`, 0001 + 0005)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `audit_logs` | `id` BIGINT identity, `actor_id`, `workspace_id`, `action` (≤64), `target_type`, `target_id` (string), `ip`, `details` JSONB, `created_at` | FK `actor_id → users` SET NULL, `workspace_id → workspaces` SET NULL; IX `actor_id`, `workspace_id`, `action`, `created_at`, and composite `ix_audit_logs_action_created_at` (`action`, `created_at`) |

The table has three roles:

- the **security/audit trail**. It is append-only by convention. See `SECURITY.md` "Known limitations": database
  permissions do not enforce this.
- the store behind the **database-backed attempt limits**. `app/security/attempt_limits.py` counts recent rows by
  `action`, optionally narrowed by `ip` or `actor_id`.
- the store for **App Builder approval decisions**: rows with action `appbuilder.approval` and `details.version` /
  `details.decision` (`services/appbuilder.py` `approval_state`). There is no separate table for them.

### 3.4 Workflow runs (`models/runs.py`, 0002–0004)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `workflow_runs` | `id`, `project_id`, `workflow_key`, `workflow_version`, `task` (text), `status`, `current_step_index`, `decision` JSONB, `provider`, `provider_simulated`, `error`, `cancel_requested`, `retry_count`, `last_retried_at`, `created_by` | FK `project_id` CASCADE, `created_by` SET NULL; **CK `status IN ('queued','running','waiting_for_approval','completed','failed','cancelled','rejected')`**; IX `project_id`, `status`, `created_at`, composite (`project_id`, `created_at`, `id`) for keyset paging |
| `step_runs` | `id`, `run_id`, `position`, `step_key`, `agent_key`, `title`, `requires_approval`, `status`, `attempts`, `input` JSONB, `summary`, `output` JSONB, `error`, `simulated` | FK `run_id` CASCADE; **UQ (`run_id`, `step_key`)**; **CK `status IN ('pending','running','succeeded','failed','skipped','awaiting_approval','approved','rejected','cancelled','interrupted')`** |
| `run_events` | `id` BIGINT, `run_id`, `step_key`, `level`, `message` | FK `run_id` CASCADE; IX `run_id`, composite (`run_id`, `id`) for polling |
| `approvals` | `id`, `run_id`, `step_run_id`, `user_id`, `decision`, `comment` (≤2000) | FK `run_id`/`step_run_id` CASCADE, **`user_id → users` RESTRICT** (only people approve); **UQ `step_run_id`** (one decision per step); **CK `decision IN ('approved','rejected')`** |

### 3.5 GitHub, repositories, snapshots (`models/github.py`, 0006–0007)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `github_oauth_states` | `id`, `state_hash` (SHA-256 of the state; single use), `user_id`, `workspace_id`, `expires_at`, `used_at` | FK `user_id`, `workspace_id` CASCADE; UQ `state_hash` |
| `github_connections` | `id`, `workspace_id`, `installation_id`, `account_login`, `account_type`, `account_id`, `repository_selection`, `status`, `simulated`, `created_by`, `revoked_at` | FK `workspace_id` CASCADE; **UQ (`workspace_id`, `installation_id`)**; **CK `status IN ('active','revoked')`**; IX `workspace_id`, `installation_id` |
| `github_installation_tokens` | `connection_id` (PK), `ciphertext` (AES-256-GCM, never plaintext), `key_id`, `expires_at` | FK `connection_id → github_connections` CASCADE |
| `project_repositories` | `id`, `project_id`, `connection_id`, `github_repository_id`, `owner`, `name`, `default_branch`, `private`, `html_url`, `simulated`, `linked_by`, `auto_ingest`, `unlinked_at`, `unlinked_by` | FK `project_id` CASCADE, `connection_id` SET NULL; **partial UQ `ux_project_repositories_active_project` on `project_id` WHERE `unlinked_at IS NULL`** (one active link per project; old links stay as history) |
| `repository_snapshots` | `id`, `project_repository_id`, `branch`, `commit_sha`, `status`, `error`, `attempts`, `file_count`, `stored_bytes`, `archive_bytes`, `skipped` JSONB, `simulated`, `requested_by` | FK `project_repository_id` CASCADE; **UQ (`project_repository_id`, `commit_sha`)**; **CK `status IN ('queued','ingesting','completed','failed')`**; **CK `commit_sha ~ '^[0-9a-f]{40}$'`**; IX `status`, (`project_repository_id`, `created_at`) |
| `snapshot_files` | `id` BIGINT, `snapshot_id`, `path` (≤1024), `parent`, `size`, `sha256`, `content_status`, `content` (UTF-8 text only) | FK `snapshot_id` CASCADE; **UQ (`snapshot_id`, `path`)**; **CK `content_status IN ('stored','binary','too_large')`**; IX (`snapshot_id`, `parent`, `path`) |
| `snapshot_directories` | `id` BIGINT, `snapshot_id`, `path`, `parent` | FK CASCADE; UQ (`snapshot_id`, `path`); IX (`snapshot_id`, `parent`, `path`) |
| `github_webhook_deliveries` | `id` BIGINT, `delivery_id` (≤64), `event`, `action`, `installation_id`, `repository_id`, `outcome`, `received_at` | **UQ `delivery_id`** (idempotency and replay rejection); IX `received_at`. No payload is stored, and the table has no tenant FK. |

A snapshot row is also the ingestion job (`status`, `attempts`). When GitHub is disconnected, the connection is
marked `revoked` and its cached token row is deleted. Snapshots stay readable.

### 3.6 Repository intelligence (`models/intelligence.py`, 0008)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `repository_analyses` | `id`, `snapshot_id`, `project_id` (isolation key), `analysis_version`, `status`, `progress`, `stage`, `error`, `attempts`, `summary` JSONB, `stats` JSONB, `ai_used`, `requested_by` | FK `snapshot_id`, `project_id` CASCADE; **UQ (`snapshot_id`, `analysis_version`)** (requests are idempotent); **CK `status IN ('queued','running','completed','failed')`**; **CK `progress BETWEEN 0 AND 100`**; IX (`project_id`, `created_at`), `status`, `snapshot_id` |
| `analysis_findings` | `id` BIGINT, `analysis_id`, `position`, `agent`, `category`, `kind`, `title`, `detail`, `confidence`, `data` JSONB | FK CASCADE; UQ (`analysis_id`, `position`); **CK `kind IN ('fact','inference','unknown','ai')`**; **CK `confidence BETWEEN 0 AND 1`**; IX (`analysis_id`, `category`, `position`) |
| `analysis_evidence` | `id` BIGINT, `finding_id`, `analysis_id`, `path`, `line_start`, `line_end`, `analysis_type`, `confidence`, `explanation` (≤500) | FK both CASCADE; **CK `line_range_valid`**: both lines NULL, or `line_start >= 1 AND line_end >= line_start`; **CK `lines_need_path`** |

Evidence points at snapshot paths and lines. Source files are not copied into these tables.

### 3.7 Engineering tasks, plans, patches, jobs, events, approvals (`models/engineering.py`, 0009)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `engineering_tasks` | `id`, `project_id`, `title`, `description`, `status`, `version` (optimistic concurrency), `current_plan_version`, `current_patch_version`, `client_request_id`, `created_by`, `cancelled_at` | FK `project_id` CASCADE; UQ (`project_id`, `client_request_id`); **CK `status IN ('draft','planning','awaiting_review','changes_proposed','awaiting_approval','approved','rejected','cancelled')`**; IX (`project_id`, `created_at`) |
| `engineering_jobs` | `id`, `task_id`, `kind`, `workflow_key`, `status`, `stage`, `progress`, `attempts`, `error`, `task_version`, `snapshot_id`, `plan_version`, `patch_version`, `steps` JSONB, `client_request_id`, `requested_by` | FK `task_id` CASCADE, `snapshot_id` SET NULL; **CK `kind IN ('plan','patch','review')`**; **CK `status IN ('queued','running','completed','failed')`**; **CK `progress BETWEEN 0 AND 100`**; **partial UQ `uq_engineering_jobs_active` on `task_id` WHERE `status IN ('queued','running')`** (one active job per task); UQ (`task_id`, `client_request_id`); IX (`task_id`, `created_at`), (`status`, `created_at`) |
| `task_plan_versions` | `id`, `task_id`, `version`, `snapshot_id`, `commit_sha`, `task_version`, `understanding`/`plan`/`plan_review` JSONB, `engine_version` | FK `task_id` CASCADE, `snapshot_id` SET NULL; UQ (`task_id`, `version`). Immutable once written. |
| `task_requirements` | `id` BIGINT, `plan_version_id`, `task_id`, `position`, `key`, `kind`, `origin`, `text`, `source` JSONB | FK CASCADE; UQ (`plan_version_id`, `key`); **CK `origin IN ('explicit','inferred')`**; IX `task_id` |
| `implementation_steps` | `id` BIGINT, `plan_version_id`, `position`, `key`, `title`, `layer`, `complexity`, JSONB lists (`requirement_keys`, `depends_on`, `files`, `risks`, `tests`, `completion_criteria`, `dependency_evidence`) | FK CASCADE; UQ (`plan_version_id`, `key`); **CK `complexity IN ('low','medium','high')`** |
| `proposed_patches` | `id`, `task_id`, `plan_version_id`, `version`, `parent_version`, `generator`, `simulated`, `summary`, `notes`/`rejected` JSONB, `digest` (64), `snapshot_id`, `base_commit_sha`, `review_status` | FK `task_id`, `plan_version_id` CASCADE, `snapshot_id` SET NULL; UQ (`task_id`, `version`); **CK `generator IN ('ai','placeholder','manual')`**; IX `plan_version_id` |
| `patch_files` | `id` BIGINT, `patch_id`, `position`, `path`, `change_type`, `base_sha256`, `new_sha256`, `line_ending`, `additions`, `deletions`, `diff`, `new_content`, `reason`, `requirement_keys`, `unit_keys` | FK CASCADE; UQ (`patch_id`, `path`); **CK `change_type IN ('add','modify','delete')`** |
| `patch_review_findings` | `id` BIGINT, `patch_id`, `position`, `category`, `severity`, `status`, `title`, `detail`, `path`, `line_start`, `line_end`, `side`, `evidence` | FK CASCADE; UQ (`patch_id`, `position`); **CK `severity IN ('critical','high','medium','low','info')`**; **CK `status IN ('confirmed','potential')`**; **CK `line_range_valid`** |
| `patch_validation_results` | `id` BIGINT, `patch_id`, `position`, `kind`, `status`, `summary`, `details` JSONB, `executed_code` | FK CASCADE; UQ (`patch_id`, `kind`); **CK `status IN ('passed','failed','warning','skipped','blocked')`**; **CK `never_executed`: `executed_code = false`** |
| `approval_records` | `id`, `task_id`, `patch_id`, `plan_version`, `patch_version`, `patch_digest`, `decision`, `comment`, `decided_by`, `decided_at`, `invalidated_at`, `invalidated_reason` | FK `task_id`, `patch_id` CASCADE, `decided_by` SET NULL; **CK `decision IN ('approved','rejected')`**; IX `patch_id`, (`task_id`, `decided_at`) |
| `engineering_task_events` | `id` BIGINT, `task_id`, `actor_id`, `kind`, `details` JSONB (versions, counts and ids only) | FK `task_id` CASCADE, `actor_id` SET NULL; IX (`task_id`, `id`) |

An approval is bound to exactly one (plan version, patch version, patch digest). A later change sets
`invalidated_at` instead of deleting the row. The model docstring says: *"Nothing in the database is ever applied to a
repository"*.

### 3.8 Execution jobs, working copies, patch application (`models/execution.py`, 0010)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `execution_environments` | `id` BIGINT, `provider`, `available`, `validated`, `capabilities` JSONB (presence facts only), `detected_at` | IX `detected_at`. No tenant key: this is host-level detection. |
| `execution_policies` | `id`, `project_id`, `version`, `policy` JSONB, `network`, `dependency_install`, `updated_by` | FK `project_id` CASCADE; **UQ `project_id`**; **CK `network_disabled`: `network = 'none'`**; **CK `dependency_install_disabled`: `dependency_install = false`** |
| `working_copies` | `id`, `task_id`, `project_id`, `snapshot_id`, `commit_sha`, `status`, `version`, `created_by`, `discarded_at` | FK `task_id`, `project_id` CASCADE, `snapshot_id` SET NULL; **CK `status IN ('active','discarded')`**; **partial UQ `uq_working_copies_active_task` on `task_id` WHERE `status = 'active'`**; IX (`project_id`, `created_at`) |
| `working_copy_files` | `id` BIGINT, `working_copy_id`, `path`, `content` (NULL = deleted), `sha256`, `application_id` | FK `working_copy_id` CASCADE, `application_id` SET NULL; UQ (`working_copy_id`, `path`); **CK `(content IS NULL) = (sha256 IS NULL)`** |
| `patch_applications` | `id`, `task_id`, `working_copy_id`, `patch_id`, `approval_id`, `plan_version`, `patch_version`, `patch_digest`, `status`, `error`, `problems`/`checks` JSONB, `client_request_id`, `requested_by`, `applied_at`, `rolled_back_at` | FKs to `engineering_tasks`, `working_copies`, `proposed_patches`, **`approval_records`** (all CASCADE); **CK `status IN ('queued','applied','failed','rolled_back','cancelled')`**; **partial UQ `uq_patch_applications_applied` on `working_copy_id` WHERE `status = 'applied'`**; UQ (`task_id`, `client_request_id`); IX `patch_id`, (`task_id`, `created_at`) |
| `applied_files` | `id` BIGINT, `application_id`, `path`, `change_type`, `before_sha256`, `before_source`, `after_sha256` | FK CASCADE; UQ (`application_id`, `path`); **CK `change_type IN ('add','modify','delete')`**; **CK `before_source IN ('snapshot','overlay','absent')`** |
| `rollback_records` | `id`, `application_id`, `status`, `reason`, `problems` JSONB, `requested_by`, `finished_at` | FK CASCADE; **CK `status IN ('queued','completed','refused','failed','cancelled')`**; IX `application_id` |
| `execution_jobs` | `id`, `task_id`, `project_id`, `workspace_id`, `working_copy_id`, `kind`, `status`, `application_id`, `rollback_id`, `policy` JSONB (frozen at request time), `command_key`, `timeout_s`, `cancel_requested`, `executed_code`, `exit_code`, `resource_usage`, `log_bytes`, `attempts`, `error`, `summary`, `client_request_id`, `requested_by` | FKs to task/project/**workspace**/working copy CASCADE, application/rollback SET NULL; **CK `kind IN ('apply','rollback','test')`**; **CK `status IN ('queued','running','completed','failed','cancelled','timed_out','interrupted','blocked')`**; **CK `only_tests_execute`: `executed_code = false OR kind = 'test'`**; **partial UQ `uq_execution_jobs_active_copy` on `working_copy_id` WHERE `status IN ('queued','running')`**; UQ (`task_id`, `client_request_id`); IX (`status`, `created_at`), (`workspace_id`, `status`), (`task_id`, `created_at`) |
| `execution_logs` | `id` BIGINT, `job_id`, `seq`, `stream`, `message` (redacted) | FK CASCADE; UQ (`job_id`, `seq`); **CK `stream IN ('system','stdout','stderr')`** |

A working copy is a copy-on-write overlay on an immutable snapshot. Only changed files are stored, and nothing is
written to the host filesystem or to a repository.

### 3.9 App Builder (`models/appbuilder.py`, 0011–0012)

| Table | Important columns | Keys and constraints |
|---|---|---|
| `app_versions` | `id`, `project_id`, `version`, `kind`, `status`, `stack`, `prompt`, `base_version`, `source_version`, `files` JSONB (complete file set on success), `changed_paths`, `deleted_paths`, `summary`, `provider`, `model`, `simulated`, `usage` JSONB, `error`, `created_by`; agent columns: `stage`, `progress`, `requirements`, `plan`, `inspection`, `review`, `improved`, `model_calls`, `cancel_requested` | FK `project_id` CASCADE, `created_by` SET NULL; **UQ (`project_id`, `version`)**; **CK `kind IN ('generate','modify','restore')`**; **CK `status IN ('queued','running','succeeded','failed','cancelled')`**; **CK `progress >= 0 AND progress <= 100`**; **partial UQ `uq_app_versions_active` on `project_id` WHERE `status IN ('queued','running')`** (one build per project); IX (`status`, `created_at`) |
| `app_build_events` | `id` BIGINT, `version_id`, `seq`, `stage`, `kind`, `level`, `message`, `data` JSONB, `simulated` | FK `version_id → app_versions` CASCADE; UQ (`version_id`, `seq`); **CK `level IN ('info','warning','error')`**. At most `MAX_EVENTS_PER_VERSION = 500` per version (application rule). |
| `app_previews` | `id`, `project_id`, `version`, `status`, `provider`, `reason`, `missing` JSONB, `url` (≤200; loopback URL from a validated provider only), `created_by`, `expires_at`, `stopped_at` | FK `project_id` CASCADE; **CK `status IN ('blocked','queued','starting','running','stopped','failed','expired')`**; IX (`project_id`, `created_at`), (`status`, `expires_at`) |

Versions are immutable after they succeed. Modify and restore always create a new row. App Builder **approval
decisions** live in `audit_logs` (§3.3), not in a table of their own.

---

## 4. Relationships (ER diagram, main entities)

```mermaid
erDiagram
    users ||--o{ user_sessions : "has"
    users ||--o{ workspace_members : "is member"
    workspaces ||--o{ workspace_members : "grants role"
    users ||--o{ workspaces : "owns (RESTRICT)"
    workspaces ||--o{ projects : "contains"
    workspaces ||--o{ audit_logs : "scopes"
    workspaces ||--o{ github_connections : "connects"
    github_connections ||--o| github_installation_tokens : "encrypted token"
    projects ||--o{ project_repositories : "links (1 active)"
    github_connections ||--o{ project_repositories : "via"
    project_repositories ||--o{ repository_snapshots : "ingests"
    repository_snapshots ||--o{ snapshot_files : "indexes"
    repository_snapshots ||--o{ repository_analyses : "analysed by"
    repository_analyses ||--o{ analysis_findings : "produces"
    analysis_findings ||--o{ analysis_evidence : "cites"
    projects ||--o{ workflow_runs : "runs"
    workflow_runs ||--o{ step_runs : "has"
    step_runs ||--o| approvals : "decided by"
    projects ||--o{ engineering_tasks : "has"
    engineering_tasks ||--o{ engineering_jobs : "queues"
    engineering_tasks ||--o{ task_plan_versions : "versions"
    task_plan_versions ||--o{ proposed_patches : "basis of"
    proposed_patches ||--o{ patch_files : "contains"
    proposed_patches ||--o{ approval_records : "approved/rejected"
    engineering_tasks ||--o{ working_copies : "overlay"
    working_copies ||--o{ patch_applications : "applied to"
    approval_records ||--o{ patch_applications : "authorises"
    working_copies ||--o{ execution_jobs : "jobs"
    execution_jobs ||--o{ execution_logs : "logs"
    projects ||--o| execution_policies : "policy"
    projects ||--o{ app_versions : "app versions"
    app_versions ||--o{ app_build_events : "events"
    projects ||--o{ app_previews : "previews"
```

### Delete behaviour (summary)

- Deleting a **workspace** cascades to members, projects, GitHub connections and OAuth states. Its `audit_logs` rows
  keep the data with `workspace_id` set to NULL. *There is no workspace-delete API route.*
- Deleting a **project** (owner only, `DELETE /projects/{id}?confirm=<name>`) cascades to runs, repository links,
  snapshots, analyses, engineering tasks with everything below them, working copies, execution jobs, policies, App
  Builder versions and previews. The service refuses while a workflow run is `running` (409).
- Deleting a **user** cascades sessions, memberships and OAuth states. Authorship columns (`created_by`,
  `requested_by`, `decided_by`, `actor_id`, …) become NULL. `workspaces.owner_id` and `approvals.user_id` are
  **RESTRICT**, so a user who owns a workspace or has approved a run step cannot be deleted. *There is no user-delete
  API route.*

---

## 5. Tenant isolation

The **workspace** is the tenant boundary (`models/tenancy.py`, `repositories/tenancy.py`).

1. **Ownership chain.** Every tenant row reaches a workspace through foreign keys:
   `workspace → project → (runs | repository links → snapshots → analyses | engineering tasks → plans/patches/jobs/working copies | app versions)`.
   Some tables also carry a denormalised key for direct filtering: `repository_analyses.project_id`,
   `working_copies.project_id`, `execution_jobs.project_id` and `execution_jobs.workspace_id`. `audit_logs` and
   `github_connections` carry `workspace_id`.
2. **Membership joins.** `repositories/tenancy.py` explains: *"Every function that returns workspace or project data
   takes the acting user's id and joins through `workspace_members`. There is deliberately no 'get project by id'
   without a user."* The same pattern appears in `runs.run_access`, `github.snapshot_access`,
   `intelligence.analysis_access` and `engineering.task_access`, which joins task → project → `workspace_members`
   with `user_id = caller`.
3. **404 vs 403.** `services/tenancy.py` and `core/errors.py`:
   - a non-member gets **404** (`NotFound`). The resource cannot be told apart from one that does not exist.
   - a member without the required role gets **403** (`Forbidden`, *"This action requires the {role} role"*).
4. **Role ranking.** `_require(role, minimum)` compares `ROLE_RANK`: viewer can read; editor can also create and
   change content; owner can also manage the workspace, members, the GitHub connection, the execution policy and
   project deletion, and can read the audit log.
5. **Cross-workspace views.** The activity feed (`/runs`, `/agents/activity`) and the App Builder app list filter by
   the caller's memberships (`services/activity.py` `_member_workspaces`). The workspace activity feed filters every
   source by that workspace's `workspace_id` or `projects.workspace_id`.
6. **Queue fairness per tenant.** Per-workspace caps exist for active workflow runs, engineering jobs, execution jobs
   and App Builder builds. The `ix_execution_jobs_workspace_status` index and the join counts in the services support
   them.

There is **no PostgreSQL row-level security**. Isolation is enforced in the application layer. All API processes
connect with the same database role.

---

## Related docs

- [SECURITY.md](../SECURITY.md): control inventory per phase
- [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md): authentication, authorization, secrets and tenant isolation
- [API_REFERENCE.md](API_REFERENCE.md): routes that read and write these tables
- [github-integration.md](github-integration.md): data model for migrations 0006/0007, retention
- [operations.md](operations.md): backup and restore, recovery
- [approval-workflow.md](approval-workflow.md): engineering approval states
- [production-readiness.md](production-readiness.md)
