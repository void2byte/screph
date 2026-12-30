"""Window titles that tell Screph instances apart.

Example: ``Screph Selector — General · launched by: MCP agent "Annotator 3" ·
started 30.11 14:32 · PID 12345``. A user-started instance with an MCP agent
working in it adds ``· working: MCP agent "codex"``.

The launch data is owned by ``utils.launch_identity``; the agent working now
comes from the external-agent activity projection and is passed in by the
caller (``ai_agent.external.window_titles``). This module only presents them.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from utils.launch_identity import (
    LAUNCHER_MCP_AGENT,
    LAUNCHER_TEST_LAB,
    LaunchIdentity,
    launch_identity,
)


def _agent(name: str) -> str:
    if name:
        return QCoreApplication.translate("LaunchTitle", "агент MCP «{name}»").format(name=name)
    return QCoreApplication.translate("LaunchTitle", "агент MCP")


def launch_owner_name(identity: LaunchIdentity, *, current_agent: str = "", last_agent: str = "") -> str:
    """The agent named as the initiator of an agent-started instance."""
    if identity.launcher != LAUNCHER_MCP_AGENT:
        return ""
    return identity.agent_name or current_agent or last_agent


def launch_owner_text(
    identity: LaunchIdentity | None = None, *, current_agent: str = "", last_agent: str = ""
) -> str:
    identity = identity or launch_identity()
    if identity.launcher == LAUNCHER_MCP_AGENT:
        return _agent(launch_owner_name(identity, current_agent=current_agent, last_agent=last_agent))
    if identity.launcher == LAUNCHER_TEST_LAB:
        return QCoreApplication.translate("LaunchTitle", "Application Test Lab")
    return QCoreApplication.translate("LaunchTitle", "пользователь")


def launch_title_details(
    identity: LaunchIdentity | None = None, *, current_agent: str = "", last_agent: str = ""
) -> str:
    """Initiator, the agent working now when it is someone else, start and PID."""
    identity = identity or launch_identity()
    parts = [QCoreApplication.translate("LaunchTitle", "запустил: {owner}").format(owner=launch_owner_text(
        identity, current_agent=current_agent, last_agent=last_agent))]
    owner = launch_owner_name(identity, current_agent=current_agent, last_agent=last_agent)
    if current_agent and current_agent != owner:
        parts.append(QCoreApplication.translate("LaunchTitle", "работает: {agent}").format(agent=_agent(current_agent)))
    # Day and month too: an instance may live past midnight.
    parts.append(QCoreApplication.translate("LaunchTitle", "старт {start}").format(start=identity.started_at.strftime("%d.%m %H:%M")))
    parts.append(QCoreApplication.translate("LaunchTitle", "PID {pid}").format(pid=identity.pid))
    return " · ".join(parts)


def window_title(base: str, *, current_agent: str = "", last_agent: str = "") -> str:
    """``base`` (project, program and mode) followed by the launch details."""
    return f"{base} · {launch_title_details(current_agent=current_agent, last_agent=last_agent)}"
