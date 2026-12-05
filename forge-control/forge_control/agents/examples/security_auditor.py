"""Example custom agent, registered alongside the built-ins in ``registry/bootstrap.py``.

It was added without changing the API, the workflow model or any other agent.
"""

from __future__ import annotations

from forge_control.agents.base import AgentSpec
from forge_control.agents.prompted import PromptedAgent


class SecurityAuditorAgent(PromptedAgent):
    spec = AgentSpec(
        key="security_auditor",
        name="Security Auditor",
        description="Audits proposed changes for security issues (injection, authz gaps, secrets, unsafe execution).",
        capabilities=frozenset({"security", "review"}),
    )
    instructions = (
        "You are an application security auditor. Examine the proposed changes for injection, broken "
        "authorization, secret exposure, unsafe deserialization and unsafe command execution. "
        "Report findings with severity and a fix for each."
    )
    output_schema = {"risk_summary": "string", "findings": "string_list", "fixes": "string_list"}
