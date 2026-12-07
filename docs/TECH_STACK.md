# Technology stack

> **Summary.** ForgeOS uses Python 3.12 for the backend (FastAPI + SQLAlchemy + Alembic on PostgreSQL) and for the
> control library, and TypeScript with Next.js 16 / React 19 / Tailwind CSS 4 for the frontend. Python dependencies
> are managed by `uv` (one workspace, `uv.lock`), JavaScript dependencies by pnpm (`pnpm-lock.yaml`). AI providers are
> reached over HTTPS with the Python standard library, not vendor SDKs (except the optional Anthropic SDK).
> Every version below is the **locked** version from `uv.lock` / `pnpm-lock.yaml`, with the declared constraint from
> `pyproject.toml` / `package.json`; where no version is pinned, this is stated.

Integration status legend: **Active** = used by the running app · **Partial** = present but only some paths use it,
or disabled by default · **Planned** = mentioned in the repository but not implemented.

---

## 1. Languages and runtimes

| Technology | Version (source) | Why / what it does | Where used | Status |
|---|---|---|---|---|
| Python | `>=3.12,<3.13` (all `pyproject.toml`); `==3.12.*` (`uv.lock`); `3.12` in CI. Patch version not pinned | Backend and control-layer language | `forge-api`, `forge-control`, `scripts/` | Active |
| TypeScript | `5.9.3` (`forge-ui/package.json`, exact) | Typed frontend code; `strict`, `noUncheckedIndexedAccess` (`tsconfig.json`) | `forge-ui` | Active |
| Node.js | `>=24` (root `package.json` `engines`); `24` in CI. Exact version not pinned | Runs Next.js dev/build/start and vitest | `forge-ui` | Active |
| SQL (PostgreSQL dialect) | — | Raw SQL for fair-claim queries, advisory locks | Workers, `app/core/locks.py` | Active |

## 2. Backend (forge-api)

| Technology | Declared → locked | Why / what it does | Where used | Status |
|---|---|---|---|---|
| **FastAPI** | `>=0.165.0` → **0.165.2** | HTTP framework: routing, dependency injection, Pydantic validation, OpenAPI docs (dev only) | `app/main.py`, `app/api/routes/*` | Active |
| Starlette | transitive → **1.10.0** | ASGI toolkit under FastAPI; custom ASGI middlewares (`CSRFMiddleware`, `RequestIdMiddleware`) | `app/security/csrf.py`, `app/core/request_id.py` | Active |
| **Uvicorn** (`[standard]`) | `>=0.54.0` → **0.55.0** | ASGI server; started with `--no-proxy-headers` and a selector event loop | `scripts/dev.ps1`, `app/core/loop.py` | Active |
| uvicorn extras | httptools **0.9.0**, watchfiles **1.3.0**, websockets **17.4**, uvloop **0.23.0** (not installed on Windows: lock marker `sys_platform != 'win32'`) | Faster HTTP parsing, reload | uvicorn | Active (uvloop: non-Windows only) |
| **Pydantic** | `>=2.14` → **2.14.4** (pydantic-core **2.50.5**) | Request/response schemas, validation | `app/schemas/*` | Active |
| **pydantic-settings** | `>=2.16` → **2.16.4** | `Settings` from `FORGE_*` env vars and repo-root `.env`; `SecretStr` for secrets | `app/core/config.py` | Active |
| **SQLAlchemy** (`[asyncio]`) | `>=2.1.9` → **2.1.10** (greenlet **3.5.6**) | ORM and query builder; async engine for requests, sync engine for worker threads | `app/models`, `app/repositories`, `app/services`, `app/core/db.py` | Active |
| **Alembic** | `>=1.20.1` → **1.20.1** (Mako **1.4.3**) | Schema migrations `0001`–`0012`; `alembic check` in CI | `forge-api/migrations` | Active |
| **psycopg** (`[binary]`) | `>=3.3.9` → **3.3.9** (+ psycopg-binary **3.3.9**) | PostgreSQL driver for both async and sync engines | `FORGE_DATABASE_URL` (`postgresql+psycopg://…`) | Active |
| **argon2-cffi** | `>=23.1` → **25.1.0** | Argon2id password hashing | `app/security/passwords.py` | Active |
| **cryptography** | `>=46` → **51.0.1** | AES-256-GCM encryption of GitHub tokens; RS256 JWTs for GitHub App auth | `app/security/credentials.py`, `app/integrations/github/app_provider.py` | Active (AES: when GitHub enabled; RS256: only `app` provider) |
| **httpx2** | `>=2.18.0` → **2.18.0** | HTTP client for the GitHub App provider; also the test-client transport (root dev group) | `app/integrations/github/app_provider.py`, tests | Partial (GitHub `app` provider is unverified live; dev uses `mock`) |
| anyio | transitive → **4.16.0** | `to_thread.run_sync` for blocking provider connection tests | `app/services/ai_providers.py` | Active |
| hatchling | `>=1.25` (build requirement only; not in `uv.lock`) | Build backend for the `forge-api` and `forge-control` packages | `pyproject.toml` | Active (packaging) |

## 3. Control library (forge-control)

| Technology | Version | Why / what it does | Where used | Status |
|---|---|---|---|---|
| Python standard library only | — | Core has `dependencies = []` so the control layer cannot depend on web frameworks, DBs or SDKs (enforced by `scripts/check_boundaries.py`) | all of `forge_control` | Active |
| `urllib.request` (stdlib) | — | HTTPS calls to Groq/OpenRouter/Gemini; redirects disabled | `providers/openai_compat.py`, `providers/pool.py` | Active |
| **anthropic** SDK | optional extra `anthropic>=1.0` → **2.17.0** (installed via `forge-control[anthropic]` in forge-api) | Claude adapter, imported lazily | `providers/anthropic.py` | Partial (only when `FORGE_LLM_PROVIDER=anthropic` + key; no verified real call) |

## 4. AI providers (external HTTP APIs)

No version numbers apply; model IDs come from `forge_control/providers/openai_compat.py`.

| Provider | Models allowed | Why | Status |
|---|---|---|---|
| **Groq** | `openai/gpt-oss-120b` (default), `openai/gpt-oss-20b` | Free-tier model for engineering, App Builder and agents | **Active**: the only entry in default `FORGE_AI_ENABLED_PROVIDERS`; real calls verified |
| OpenRouter | any `vendor/model:free` with live $0 pricing (suggested `google/gemma-4-31b-it:free`, `google/gemma-4-26b-a4b-it:free`) | Alternative free models | **Partial**: adapter in code, disabled by default; key and $0 pricing verified, real generations returned 429 |
| Gemini | `gemini-2.5-flash` (default), `gemini-2.5-flash-lite` | Alternative free models | **Partial**: adapter in code, disabled; never called (needs `FORGE_GEMINI_FREE_TIER_ATTESTED=true`) |
| Anthropic (Claude) | default `claude-opus-5-5` | Optional server-default provider | **Partial**: adapter present, not selectable per request |
| Mock | — | Deterministic `[MOCK]` output for tests and keyless setups | Active (code default `FORGE_LLM_PROVIDER=mock`; used by tests) |

## 5. Database and external services

| Technology | Version | Why / what it does | Status |
|---|---|---|---|
| **PostgreSQL** | **19** for local development (`scripts/db_setup.py` and retention scripts check for it); **17** in CI (`postgres:17` service image) | Single source of truth and job queue (`FOR UPDATE SKIP LOCKED`, advisory locks, JSONB) | Active |
| GitHub REST API | not versioned in code | Repository listing and tarball download through a read-only GitHub App | Partial: `app` provider implemented but unverified live; dev uses `mock` |
| JEV decision engine | — | External decision engine | Planned: adapter shell only (`decisions/jev.py`), rules engine answers |

## 6. Frontend (forge-ui)

| Technology | Declared → locked | Why / what it does | Where used | Status |
|---|---|---|---|---|
| **Next.js** | `16.5.0` (exact) | App Router pages, server-side `/api/*` rewrite to forge-api, request `proxy.ts` for CSP | `forge-ui/app`, `next.config.ts`, `proxy.ts` | Active |
| **React** / react-dom | `19.3.1` (exact) | UI components and hooks (client components) | `app/`, `components/`, `features/` | Active |
| **Tailwind CSS** | `4.3.5` (exact) | Utility CSS with design tokens in `app/globals.css` | all components | Active |
| @tailwindcss/postcss | `4.3.5` (exact) | Tailwind 4 PostCSS plugin | `postcss.config.mjs` | Active |
| PostCSS | transitive: **8.5.23** (via next) and **8.5.34** (via Tailwind plugin, vite) | CSS processing | build | Active |
| **Vitest** | `5.1.2` (exact), Vite **8.4.1** transitive | Unit/component tests (`environment: 'node'`) | `forge-ui/tests`, `vitest.config.ts` | Active |
| @types/node / @types/react / @types/react-dom | `24.19.4` / `19.3.3` / `19.3.0` | Type definitions | typecheck | Active |
| **pnpm** | `12.26.0` (`packageManager`, lockfile `lockfileVersion: '9.0'`) | Package manager; workspace = `forge-ui`; install scripts blocked (`allowBuilds: {}`) | root | Active |
| corepack | version not pinned (ships with Node) | Runs the pinned pnpm (`corepack pnpm@12.26.0 …`) | README, scripts | Active |

## 7. Tooling, testing and CI

| Technology | Version | Why / what it does | Status |
|---|---|---|---|
| **uv** | version not pinned (CI: `astral-sh/setup-uv@v6`; lockfile format `version = 1, revision = 5`) | Python env + dependency manager; one `.venv` for the workspace | Active |
| **pytest** | `>=8.3` → **9.2.0** | Python tests (`--import-mode=importlib`), forge-api tests use a real PostgreSQL test database | Active (forge-api ~552 tests, forge-control 639 passed) |
| vitest | 5.1.2 | UI tests | Active (372 passed) |
| `tsc --noEmit` | TypeScript 5.9.3 | Typecheck (`pnpm --filter forge-ui typecheck`) | Active (0 errors) |
| GitHub Actions | `actions/checkout@v4`, `astral-sh/setup-uv@v6`, `pnpm/action-setup@v4`, `actions/setup-node@v4` | CI: boundaries, pytest, `alembic check`, UI test/typecheck/build | Active |
| PowerShell scripts | Windows PowerShell | Local setup/dev/migrate/test (`scripts/*.ps1`) | Active |
| Mermaid | — (rendered by the Markdown viewer) | Diagrams in docs | Docs only |

## 8. Planned / not present

| Item | Evidence | Status |
|---|---|---|
| Docker / container sandbox | `DockerSandboxProvider`, `ContainerPreviewProvider` only detect a CLI; `infra/README.md` lists a planned sandbox image | Planned (blocked; nothing executes) |
| docker-compose for local PostgreSQL | `infra/README.md` | Planned (file does not exist) |
| Redis / message broker | Not used; PostgreSQL is the queue ([production-readiness.md](production-readiness.md)) | Not used |
| Metrics / tracing | Not implemented | Planned |

## Related docs

- [architecture.md](architecture.md) (ARCHITECTURE) · [INTERNAL_WORKING.md](INTERNAL_WORKING.md) · [REPOSITORY_STRUCTURE.md](REPOSITORY_STRUCTURE.md)
- [operations.md](operations.md) (configuration) · [production-readiness.md](production-readiness.md) · [TESTING_REPORT.md](TESTING_REPORT.md)
- [../README.md](../README.md) · [../CONTRIBUTING.md](../CONTRIBUTING.md)
