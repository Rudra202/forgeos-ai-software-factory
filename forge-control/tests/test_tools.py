from typing import Any, Mapping

import pytest

from forge_control.tools import Tool, ToolPermissionError, ToolRegistry, ToolResult, ToolSpec


class ReadTool(Tool):
    spec = ToolSpec(key="repo_read", description="read files", permissions=frozenset({"repo:read"}))

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        path = args.get("path")
        if not isinstance(path, str):
            return ToolResult(ok=False, error="path is required")
        return ToolResult(ok=True, output=f"contents of {path}")


class ExecTool(Tool):
    spec = ToolSpec(key="exec", description="run", permissions=frozenset({"exec:sandboxed"}))

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        return ToolResult(ok=True)


def test_invoke_validates_args() -> None:
    t = ReadTool()
    assert t.invoke({"path": "a.py"}).ok
    assert not t.invoke({}).ok


def test_resolve_returns_only_requested_tools() -> None:
    reg = ToolRegistry()
    reg.add(ReadTool())
    reg.add(ExecTool())
    assert list(reg.resolve(["repo_read"])) == ["repo_read"]


def test_resolve_enforces_granted_permissions() -> None:
    reg = ToolRegistry()
    reg.add(ReadTool())
    reg.add(ExecTool())
    assert "repo_read" in reg.resolve(["repo_read"], granted={"repo:read"})
    with pytest.raises(ToolPermissionError):
        reg.resolve(["exec"], granted={"repo:read"})


def test_tool_spec_key_validated() -> None:
    with pytest.raises(ValueError):
        ToolSpec(key="Bad Key", description="x")
