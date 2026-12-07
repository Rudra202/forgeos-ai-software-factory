# App Builder live preview: status and approval request

## Status: BLOCKED (by design, on this machine)

The App Builder has a complete preview lifecycle: API, persistence, audit, expiry and UI. A preview request is
recorded with status `blocked`, the reason, and the list of missing prerequisites. **Nothing is executed**: not in
the API process, not on the host, not in tests.

## Why

Previewing a generated Next.js app means running `npm install` (package install scripts plus network access) and
`next dev` (arbitrary generated JavaScript). That is untrusted code. It may only run where every boundary in
`REQUIRED_PREVIEW_ISOLATION` (`forge_control/appbuilder/preview.py`) is enforced:

| Boundary | Meaning |
|---|---|
| filesystem | no host filesystem access except an ephemeral workspace |
| network / network_egress_blocked | no outbound network (dependencies come from a pre-built, pinned image) |
| loopback_only_port | the preview port is bound to 127.0.0.1 only |
| cpu, memory, pids, disk | hard resource limits |
| no_host_credentials, no_container_socket | no secrets, no `.env`, no Docker socket inside |
| ephemeral_workspace | destroyed on stop or expiry (`FORGE_APP_BUILDER_PREVIEW_TTL_SECONDS`) |

Read-only inspection of this machine (2026-12-07; nothing was changed): **Windows 11 Home**.

| Runtime | Found? |
|---|---|
| Docker / Podman / nerdctl CLI | no |
| Docker Desktop | no |
| WSL Linux distribution | no (`wsl.exe` stub only) |
| Windows Sandbox | not available on Home |
| Hyper-V (`vmms`) | not available on Home |

A plain subprocess, a separate folder or a separate user account is **not** isolation, so none of them is used as a
fallback.

## Approval request: safest practical setup for this PC

Recommended: **WSL2 + a rootless container engine**. This needs your approval and admin rights, and includes a reboot.

1. Enable WSL2 and install a Linux distribution (`wsl --install`). This is a Windows feature change plus a reboot.
2. Install a container engine **inside WSL2**: Podman (rootless, preferred) or Docker Desktop with the WSL2 backend.
3. Build a pinned preview base image with Node 24 and the allow-listed dependencies (next, react, react-dom,
   typescript, @types/*) pre-installed, so previews never need network access.
4. Implement and validate `ContainerPreviewProvider.start/stop` with:
   `--network none` (proxying only the app port on 127.0.0.1), `--read-only` with a tmpfs workspace,
   `--memory 512m --cpus 1 --pids-limit 256`, `--cap-drop ALL`, `--security-opt no-new-privileges`, a non-root user,
   no volume mounts from the host, the files copied in via `podman cp`, and automatic removal on stop or TTL.
5. Add isolation tests: network egress refused, no host paths visible, limits enforced, container removed. Only then
   set `validated=True` and `FORGE_APP_BUILDER_PREVIEW_PROVIDER=container`.

Estimated effort after approval: about half a day of implementation and validation.

Alternative, not recommended as the primary path: a browser-sandboxed preview that renders the generated React
pages in a sandboxed `<iframe>` (opaque origin, CSP blocking network). It needs a transpiler dependency, executes
generated code in each viewer's browser, and only approximates a Next.js app (no server components or routing).
