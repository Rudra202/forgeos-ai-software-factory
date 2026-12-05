"""Tool interface and registry. Agents receive only the tools they declare."""

from forge_control.tools.base import Tool, ToolResult, ToolSpec
from forge_control.tools.registry import ToolPermissionError, ToolRegistry

__all__ = ["Tool", "ToolPermissionError", "ToolRegistry", "ToolResult", "ToolSpec"]
