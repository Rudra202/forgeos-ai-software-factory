# forge-ui

Next.js (App Router) + React + TypeScript + Tailwind front end of ForgeOS.

## Responsibility

Presentation only: login/registration, dashboard, workspaces, projects, GitHub connection,
agent registry, workflow runs, logs and review/approval screens.

- **No business logic in components.** Components render; hooks (`hooks/`) manage state;
  `lib/api.ts` is the only place that talks to the backend.
- **No secrets.** The browser talks only to this origin. `next.config.ts` proxies `/api/*` to
  forge-api server-side (`FORGE_API_URL`), so the session cookie is same-origin and no API keys
  or GitHub tokens ever reach the client.
- **Access control is enforced by forge-api.** Any UI hiding is cosmetic.

## Layout

```
app/          routes (App Router)
components/   presentational components
features/     feature modules (Phase 2+)
hooks/        client state/data hooks
lib/          API client and shared utilities
tests/        vitest unit tests
```

## Commands (from repo root)

```powershell
corepack pnpm@12.26.0 --filter forge-ui dev        # http://localhost:3000
corepack pnpm@12.26.0 --filter forge-ui build
corepack pnpm@12.26.0 --filter forge-ui test
corepack pnpm@12.26.0 --filter forge-ui typecheck
```
