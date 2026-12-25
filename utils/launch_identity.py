"""Who started this Screph process and when, for the titles of its windows.

Several Screph instances often run side by side: the user's own and those that
external agents start over MCP (``ai_agent.external.control launch``). Window
titles name the initiator, the start time and the process so that each window
can be matched to its process.

The launch kind is recorded once from the command line. An agent can name
itself at launch (``--agent-name``, its chat). The MCP agent working with the
instance now is a separate, changing fact owned by the external-agent activity
projection. Names are labels only: they grant nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import os
from threading import Lock

LAUNCHER_USER = "user"
LAUNCHER_MCP_AGENT = "mcp_agent"
LAUNCHER_TEST_LAB = "test_lab"
LAUNCHERS = (LAUNCHER_USER, LAUNCHER_MCP_AGENT, LAUNCHER_TEST_LAB)
AGENT_NAME_LIMIT = 64

# Imported first thing by main.py: close to the start of the process.
_PROCESS_STARTED_AT = datetime.now()


@dataclass(frozen=True)
class LaunchIdentity:
    launcher: str = LAUNCHER_USER
    started_at: datetime = _PROCESS_STARTED_AT
    pid: int = os.getpid()
    agent_name: str = ""


_lock = Lock()
_identity = LaunchIdentity()


def agent_label(value) -> str:
    """One printable line of at most ``AGENT_NAME_LIMIT`` characters, or ""."""
    if not isinstance(value, str):
        return ""
    text = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    return text[:AGENT_NAME_LIMIT].strip()


def record_launch(launcher: str, *, agent_name: str = "") -> LaunchIdentity:
    """Record how this process was started; called once by ``main.py``."""
    if launcher not in LAUNCHERS:
        raise ValueError(f"Unknown Screph launcher: {launcher!r}")
    global _identity
    with _lock:
        _identity = replace(
            _identity,
            launcher=launcher,
            agent_name=agent_label(agent_name) if launcher == LAUNCHER_MCP_AGENT else "",
        )
        return _identity


def launch_identity() -> LaunchIdentity:
    with _lock:
        return _identity
