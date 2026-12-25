"""The person's switch of the access which connected agents have to Screph.

``AIAgentSettingsAccess.connected_agents_enabled`` reads it. While it is off the broker answers only the
tools of ``control_catalog.WITHOUT_ACCESS``.
"""

from __future__ import annotations

from ..settings_access import AIAgentSettingsAccess
from .activity import external_agent_activity

ACCESS_KEY = "ai_agent.connected_agents.enabled"


def set_connected_agents_access(settings, allowed: bool) -> bool:
    """GUI thread. False: the choice was not saved. As a rule it holds all the same until Screph is closed.

    Closing stops the open work of the agents as the "Stop" button does; what waits for them stays.
    Opening begins nothing. A draft of the settings closes nothing before it is applied: the owners of
    the work read the settings of the program.
    """
    access = AIAgentSettingsAccess(settings)
    before = access.connected_agents_enabled()
    saved = settings.set_setting(ACCESS_KEY, bool(allowed)) is not False
    if saved or access.connected_agents_enabled() != before:
        external_agent_activity().access_changed.emit()
    return saved


__all__ = ["ACCESS_KEY", "set_connected_agents_access"]
