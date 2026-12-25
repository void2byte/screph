"""Titles of the process windows with the MCP agent working in this instance.

Both windows of a process (Selector and "Settings and tools") use the same
details, so the pair of one process is recognizable among several instances.
Callers refresh on ``external_agent_activity().changed``.
"""

from __future__ import annotations

from ai_agent.external.activity import external_agent_activity
from ui_common.launch_title import launch_title_details, window_title


def _agents() -> dict[str, str]:
    snapshot = external_agent_activity().snapshot()
    return {"current_agent": snapshot["current_client"], "last_agent": snapshot["last_client"]}


def process_window_title(base: str) -> str:
    return window_title(base, **_agents())


def process_details() -> str:
    return launch_title_details(**_agents())
