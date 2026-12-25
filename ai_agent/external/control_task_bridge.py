"""Tools of an admitted task through the application's own connection."""

import logging

from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpCall, McpLeaseClosed
from . import refusals


def task_tool_schema():
    from .session import external_catalog

    tools = external_catalog()
    return {
        "type": "object", "additionalProperties": False,
        "properties": {
            "task_id": {"type": "string", "minLength": 1, "maxLength": 128,
                        "description": "control_task_id of screph_app_open_task."},
            "tool": {"enum": [tool.name for tool in tools]},
            "arguments": {"type": "object"},
        },
        "required": ["task_id", "tool", "arguments"],
        "oneOf": [{"properties": {"tool": {"const": tool.name},
                                  "arguments": dict(tool.input_schema)}} for tool in tools],
    }


def call_task(server: AuthenticatedLoopbackMcpServer, tool: str, arguments: dict, received: McpCall):
    """Worker only: the task's server admits the call, the client's own call object goes with it.

    The result is the task's own, with MCP images. A failure has an unknown
    outcome and must not repeat the action.
    """
    try:
        return server.call_in_process(tool, arguments, received)
    except McpLeaseClosed:
        return refusals.refusal("agent.control.task_inactive")
    except Exception as exc:
        logging.getLogger(__name__).warning("agent.control.task_call_failed tool=%s error=%s",
                                            tool, type(exc).__name__)
        return {**refusals.refusal("agent.control.task_call_failed"), "status": "failed"}
