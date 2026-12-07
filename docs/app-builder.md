# App Builder (prompt-to-app POC)

Describe an application in plain language. ForgeOS generates a **Next.js + React + TypeScript** project as real
source files, which you can inspect, refine in conversation, roll back and download as a ZIP.

> **Status: internal POC.** Generation is real when an AI provider is configured (see below). Without one, the
> builder runs in a clearly labelled **demo mode**. **Live preview is not available**: ForgeOS never executes
> generated code, and no validated isolated sandbox exists on this host.

## User journey

1. Sign in, then open **App builder** in the top navigation (`/builder`).
2. Choose a workspace where you are an editor or owner, name the app and describe it. Click **Generate app**.
   This creates a normal ForgeOS project, so workspace membership, roles and audit apply, and queues version 1.
3. The app page (`/builder/{projectId}`) shows build status, the file tree, a code viewer, the conversation,
   the version history and a **Download ZIP** button.
4. Type a change request (e.g. "add a dark mode toggle") and click **Request change**. The model receives the saved
   current version and returns only the files it adds, changes or deletes. The result is a **new version**.
5. **Restore** any earlier version. This creates a new version with that version's files; history is never rewritten.
6. **Download ZIP** for any successful version, then run it locally: `npm install && npm run dev`.

## AI provider

| Configuration (`.env`, then restart the API) | Behaviour |
|---|---|
| `FORGE_LLM_PROVIDER=anthropic`, `FORGE_LLM_API_KEY=<key>` (optional `FORGE_LLM_MODEL`, default `claude-opus-5-5`) | **AI mode**: each Generate / Request change is **one real, billed model call** (up to `FORGE_LLM_MAX_OUTPUT_TOKENS`, default 16000, timeout `FORGE_APP_BUILDER_TIMEOUT_SECONDS`). Versions show `AI: anthropic / <model>` |
| Anything else (default `mock`, or a missing key) | **Demo mode**: a fixed Next.js template, labelled on the page, in the README, in the summary (`[DEMO]`) and with `simulated=true`. A change request is only recorded in `app/changes.json`; it is not implemented |

`python -m uv run python scripts/llm_readiness.py` shows which provider is selected without contacting it.
`FORGE_ENGINEERING_USE_LLM` does **not** affect the App Builder.

Provider failures (bad key, rate limit, timeout, refusal, truncated output) mark the version **failed** with the
reason. Mock output is never substituted for a failed AI call.

## Safety

- **Output validation** (`forge_control/appbuilder/files.py`): only relative POSIX paths, with no `..`, absolute
  paths, drive letters, backslashes, control characters, `.env*`, `.git`, `node_modules` or `.next`. Extensions are
  allow-listed, there are no case-insensitive duplicates or file/directory clashes, and text content contains no NUL.
  Limits: 80 files, 200 KB per file, 1.5 MB per version, 40 changed files per modification. Malformed JSON or any
  invalid file fails the whole version ("nothing was saved").
- **No symlinks**: a file is a (path, text) pair in PostgreSQL; ZIP entries are written as regular `0644` files
  under one `<app>-v<N>/` folder, and paths are re-validated at export.
- **Nothing is executed**: the worker only calls the model and the database. Generated code is never written to disk
  by ForgeOS and never run in the API process or anywhere else.
- **Authorization**: everything goes through `project_access`. Non-members get 404; viewers can read and download;
  editors and owners can generate, modify and restore. Archived projects are read-only. Mutations need the CSRF
  header.
- **No silent overwrites**: a modification or restore must name the current version (`base_version`); otherwise 409.
  One build at a time per project. Results are discarded if the app moved on during the build.
- **Limits**: `FORGE_APP_BUILDER_MAX_REQUESTS_PER_HOUR` per user (audit-log backed, 429 with Retry-After) and
  `FORGE_APP_BUILDER_MAX_ACTIVE_PER_WORKSPACE` queued or running builds.
- **Audit**: `appbuilder.generate`, `appbuilder.modify`, `appbuilder.restore` and `appbuilder.export`.

## Preview

Not available. Previewing a Next.js app means installing dependencies and running generated code, which needs a
validated isolation runtime (container or VM with no network, no host mounts or credentials, and resource limits;
see [sandbox-architecture.md](sandbox-architecture.md)). None is validated on this host, and Docker, WSL and VMs
were not assumed or installed. The UI shows an explicit "Live preview unavailable" panel instead.

## API (`/api/v1`)

| Method & path | Purpose | Role |
|---|---|---|
| `GET /app-builder/status` | Mode (ai/demo), provider, model, configuration message, preview availability | any user |
| `GET /app-builder/apps` | Apps in your workspaces with their latest version | member |
| `POST /app-builder/apps` | `{workspace_id, name, prompt}` → project + queued version 1 | editor |
| `GET /projects/{id}/app` | Current version, active build, version history | viewer |
| `POST /projects/{id}/app/versions` | `{prompt, base_version}` → queued modification (or generation if none succeeded) | editor |
| `GET /projects/{id}/app/versions/{v}` | Version with all files | viewer |
| `POST /projects/{id}/app/versions/{v}/restore` | `{base_version}` → new version with v's files | editor |
| `GET /projects/{id}/app/versions/{v}/download` | ZIP of a successful version | viewer |

Data: table `app_versions` (migration `0011`, additive). Each row is both the build job and the immutable
version snapshot.

## Known limitations

- Single stack (Next.js/React/TypeScript); no live preview; generated apps are not compiled or tested by ForgeOS.
- One model call per request (non-streaming, ≤16k output tokens), so very large apps may come back truncated;
  the version then fails with `truncated`. Modifications send the whole current version (up to 400k characters).
- Builds run on a thread inside the single API process (same as the other workers); a restart marks in-flight
  builds failed.
- No manual file editing in the UI; changes go through conversation or restore.
