# Sandbox architecture

## Principles

- **Isolation must be enforced, not assumed.** A subprocess is not isolation, and neither is a separate directory. A provider may set `validated=True` only when it enforces every boundary in `REQUIRED_ISOLATION`:

  | Boundary | Requirement |
  |---|---|
  | `filesystem` | No host filesystem visible |
  | `network` | No network |
  | `cpu`, `memory`, `pids`, `disk` | Hard limits |
  | `no_host_credentials` | No host environment, keys or tokens |
  | `no_container_socket` | No Docker or Podman socket |
  | `ephemeral_workspace` | Created per job and destroyed after |

  Each boundary must be enforced with a reviewed mechanism that has been tested on that host.
- **Nothing executes on the API host.** ForgeOS never spawns a process for repository code: no `subprocess`, `os.system` or shell.
- **Policy is the only source of commands.** Commands come from fixed argument-vector templates. Model output and repository files can't add, change or select commands.

## Interfaces (`forge_control/execution/sandbox.py`)

```
SandboxProvider
  capabilities() -> SandboxCapabilities(provider, available, validated, isolation{boundary: bool}, reason, detected)
  run(SandboxRequest(files, command, policy), CancelToken) -> SandboxResult(status, executed_code, exit_code,
                                                                      stdout, stderr, duration_s, resource_usage)
```

- **`can_execute`** is true only if the provider is available, validated, and enforces every required boundary.
- **The worker** sends a `test` job to `run` only when `can_execute` holds. A provider that returns `executed_code=False` can never make a job report executed code. The database also forbids `executed_code` for non-test jobs.
- **`SandboxRequest.files`** is the materialized working copy: snapshot plus overlay, validated relative paths only, capped by the policy's disk limit. The provider writes these into its own disposable workspace.
- **Cancellation.** A watcher thread polls the job's `cancel_requested` flag and sets the `CancelToken`, which providers must honour.

## Providers

| Provider | Selected by | Status |
|---|---|---|
| `DisabledSandboxProvider` | `FORGE_EXECUTION_MODE=disabled` (default) or `static` | Never executes; every request is BLOCKED |
| `DockerSandboxProvider` | `FORGE_EXECUTION_MODE=docker` | **Detection only.** Reports whether a Docker CLI or engine endpoint exists; never runs anything; BLOCKED |

No other provider can be configured. The test suite uses a clearly named test double (`NoExecOrchestrationProvider`) that executes nothing; it exercises job orchestration only, and its results are not sandbox results.

## Host capability detection

`detect_host()` only checks for presence: `docker`/`podman` on `PATH`, the Docker engine pipe or socket, and the `wsl` launcher. It runs nothing, connects to nothing and installs nothing. The result is stored in `execution_environments` at API startup.

On the development machine (checked manually, read-only, 2026-12-06):

| Check | Result |
|---|---|
| Docker CLI / Podman CLI | not installed |
| Docker engine pipe | absent |
| WSL | `wsl.exe` present, but reports "The Windows Subsystem for Linux is not installed" |
| OS | Windows 11 Home: no Hyper-V or Windows Sandbox feature |
| Hypervisor present | yes; firmware virtualization flag reports false |
| Resources | 22 logical CPUs, 31.4 GB RAM, ~243 GB free disk |

**Conclusion: no safe runtime. Execution is BLOCKED.** Nothing was installed or enabled, and no Windows security settings were changed.

## What a future validated provider must do

1. **Run in a disposable runtime.** Each job gets a fresh container or microVM.
   - Image: a minimal, pinned and digest-verified image per language.
   - Process: a non-root user; read-only root filesystem; no capabilities; seccomp/AppArmor.
   - Isolation: no host mounts except a fresh, size-limited scratch volume; no Docker socket; `--network none`.
   - Limits: memory, CPU, pids and disk.
   - Timeout: a wall-clock limit that kills the whole runtime.
2. **Control inputs.** Copy `SandboxRequest.files` in, and pass only `policy.environment()`. No host environment and no credentials.
3. **Bound outputs.** Stream bounded stdout and stderr, return exit code and resource usage, and destroy everything afterwards.
4. **Prove it.** Self-tests must run in CI on the target host before `validated=True` is set:
   - network reachability must fail;
   - host files must be unreadable;
   - a fork bomb, a memory hog and a disk filler must each be contained;
   - the timeout must kill the runtime;
   - cancellation must work.

   Report each as passed or failed. Never assume.
5. **Dependencies come only from a cache.** Use a pre-populated, read-only dependency cache built from lockfiles by a separate, network-restricted mirror job, with install scripts disabled. Until that exists, dependency installation stays off; see [execution-policies.md](execution-policies.md).

## Runtime isolation tests: BLOCKED

These can't be tested on this host and are not simulated:
- filesystem isolation;
- network isolation;
- CPU, memory and process limits;
- disk limits;
- host credential access;
- container socket access;
- malicious package scripts during installation (installation is disabled).

What *is* tested:
- the providers refuse to execute;
- the API refuses to queue test jobs;
- the database forbids claiming code was executed for non-test jobs;
- the orchestration path (timeouts, cancellation, bounded and redacted logs), using a double that executes nothing.
