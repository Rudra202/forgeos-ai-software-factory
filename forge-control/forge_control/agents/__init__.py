"""Agent interface and registry."""

from forge_control.agents.base import Agent, AgentSpec
from forge_control.agents.registry import AgentRegistry

__all__ = ["Agent", "AgentRegistry", "AgentSpec"]
