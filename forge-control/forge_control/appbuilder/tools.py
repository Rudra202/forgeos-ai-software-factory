"""Restricted tool model for the App Builder agent (groundwork for future agent capabilities).

Only explicitly registered tools can be called, only when every permission they declare has been granted, and
only with arguments that match their declared schema. Every call, including refused ones, is recorded.

* All tools work on the **in-memory draft** of the app (a list of ``AppFile``). None of them touches the host
  filesystem, the network, the shell, environment variables or credentials. Those permissions do not exist here
  and cannot be granted (``FORBIDDEN_PERMISSIONS``).
* ``sandbox.run_checks`` (permission ``exec:sandboxed``) is registered but **always disabled**. It returns a
  refusal and runs nothing. Enabling it needs a separately implemented, validated and approved sandbox, and this
  module has no code path that can execute anything.
* The model is not given tool access in this version. The agent itself calls ``files.list``, ``files.read`` and
  ``inspect.static``. Nothing is reported as executed, compiled or tested unless a tool actually did it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from forge_control.appbuilder.files import AppFile
from forge_control.appbuilder.inspection import inspect_app
from forge_control.intelligence.redaction import redact
from forge_control.registry.base import UnknownKeyError
from forge_control.tools import Tool, ToolRegistry, ToolResult, ToolSpec

READ = "app:read"
INSPECT = "app:inspect"
EXEC_SANDBOXED = "exec:sandboxed"
GRANTABLE_PERMISSIONS = frozenset({READ, INSPECT, EXEC_SANDBOXED})
FORBIDDEN_PERMISSIONS = frozenset({"fs:host", "fs:write", "net", "network", "shell", "exec:host", "secrets", "env"})
DEFAULT_GRANTS = frozenset({READ, INSPECT})
MAX_READ_CHARS = 100_000
MAX_CALLS = 200

Draft = Callable[[], list[AppFile]]


@dataclass(frozen=True)
class ToolCall:
    tool: str
    ok: bool
    error: str | None = None


class _DraftTool(Tool):
    #: Argument name -> required Python type. Unknown arguments are refused.
    args: dict[str, type] = {}

    def __init__(self, draft: Draft) -> None:
        self._draft = draft


class ListFilesTool(_DraftTool):
    spec = ToolSpec("files.list", "List the draft's file paths and sizes.", frozenset({READ}))

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        return ToolResult(True, [{"path": f.path, "bytes": len(f.content.encode("utf-8"))} for f in self._draft()])


class ReadFileTool(_DraftTool):
    spec = ToolSpec("files.read", "Read one draft file (secrets redacted, size-limited).", frozenset({READ}))
    args = {"path": str}
    required = ("path",)

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        f = next((f for f in self._draft() if f.path == args["path"]), None)
        if f is None:
            return ToolResult(False, error="No such file in the draft")
        return ToolResult(True, redact(f.content[:MAX_READ_CHARS]).text)


class StaticInspectionTool(_DraftTool):
    spec = ToolSpec("inspect.static", "Run the deterministic static inspection (no execution).",
                    frozenset({INSPECT}))
    args = {"expected_routes": list}

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        routes = [r for r in args.get("expected_routes", []) if isinstance(r, str)]
        return ToolResult(True, inspect_app(self._draft(), expected_routes=routes))


class DisabledSandboxChecksTool(_DraftTool):
    """Placeholder for future sandboxed type-check/build/test runs. It never executes anything."""

    spec = ToolSpec("sandbox.run_checks", "Type-check/build/test the draft in an isolated sandbox (DISABLED).",
                    frozenset({EXEC_SANDBOXED}))
    args = {"check": str}

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        return ToolResult(False, error="Execution is disabled: no approved, validated sandbox is available. "
                                       "Nothing was run.")


class AgentToolbox:
    """Permission-checked access to the registered tools."""

    def __init__(self, draft: Draft, *, granted: Iterable[str] = DEFAULT_GRANTS) -> None:
        granted_set = frozenset(granted)
        forbidden = granted_set & FORBIDDEN_PERMISSIONS
        unknown = granted_set - GRANTABLE_PERMISSIONS - FORBIDDEN_PERMISSIONS
        if forbidden or unknown:
            raise ValueError(f"Permissions cannot be granted to the App Builder agent: "
                             f"{sorted(forbidden | unknown)}")
        self.granted = granted_set
        self.calls: list[ToolCall] = []
        self._registry = ToolRegistry()
        for tool in (ListFilesTool(draft), ReadFileTool(draft), StaticInspectionTool(draft),
                     DisabledSandboxChecksTool(draft)):
            self._registry.add(tool)

    def available(self) -> list[str]:
        """Keys of tools whose permissions are all granted."""
        return [k for k in self._registry.keys() if self._registry.get(k).spec.permissions <= self.granted]

    def registered(self) -> list[str]:
        return self._registry.keys()

    def call(self, key: str, args: Mapping[str, Any] | None = None) -> ToolResult:
        args = {} if args is None else args
        if len(self.calls) >= MAX_CALLS:
            return self._record(str(key)[:64], ToolResult(False, error="Tool call limit reached"))
        try:
            tool = self._registry.get(key)
        except (UnknownKeyError, TypeError):
            return self._record(str(key)[:64], ToolResult(False, error="Unknown tool"))
        if not tool.spec.permissions <= self.granted:
            return self._record(key, ToolResult(False, error="Permission denied"))
        schema: dict[str, type] = getattr(tool, "args", {})
        if not isinstance(args, Mapping) or any(k not in schema or not isinstance(v, schema[k])
                                                for k, v in args.items()):
            return self._record(key, ToolResult(False, error="Invalid arguments"))
        if any(k not in args for k in getattr(tool, "required", ())):
            return self._record(key, ToolResult(False, error="Invalid arguments"))
        try:
            result = tool.invoke(args)
        except Exception:  # noqa: BLE001 - a tool bug must not leak details or stop the agent
            result = ToolResult(False, error="Tool failed")
        return self._record(key, result)

    def _record(self, key: str, result: ToolResult) -> ToolResult:
        self.calls.append(ToolCall(key, result.ok, result.error))
        return result
