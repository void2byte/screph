"""Agent-owned tool schemas composed with the shared MCP transport."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from runtime.agent_hosts.mcp_server import (
    AuthenticatedLoopbackMcpServer,
    McpToolSpec,
)


class ApplicationMcpServer(AuthenticatedLoopbackMcpServer):
    """Expose the Agent's revocable catalog through authenticated MCP."""

    def __init__(self, service: Any) -> None:
        from ai_agent.chat.application_guidance import MCP_DOMAIN_GUIDANCE
        self.service = service
        super().__init__(
            server_name="screph_application",
            catalog=_agent_tool_catalog,
            call_tool=self._call_tool,
            close_callback=service.close,
            instructions=MCP_DOMAIN_GUIDANCE,
        )

    def _call_tool(self, name: str, arguments: Mapping[str, Any]):
        if name == "screph_catalog":
            return self.service.describe_catalog()
        if name == "screph_call":
            return self.service.call_content(
                str(arguments["name"]),
                dict(arguments["arguments"]),
            )
        if name == "screph_skills":
            return self.service.read_skills(dict(arguments))
        raise ValueError("The application tool is not available in this conversation.")


def _agent_tool_catalog() -> Sequence[McpToolSpec]:
    """The Agent owns these schemas; transport only validates and calls."""

    from runtime.agent_skills.tools import skill_tool_spec

    return (
        McpToolSpec(
            name="screph_catalog",
            description=(
                "List the currently available Screph application tools and their "
                "exact argument schemas."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ),
        McpToolSpec(
            name="screph_call",
            description=(
                "Call a tool from screph_catalog. Follow its execution mode: "
                "prepare_for_confirmation produces a proposal for user review; "
                "execute_on_user_request starts playback only on an explicit user request."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["name", "arguments"],
                "additionalProperties": False,
            },
        ),
        skill_tool_spec(),
    )


__all__ = ["ApplicationMcpServer"]
