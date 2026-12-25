"""Qt UI surfaces for the built-in agent."""

from .proactive_popup import AgentProactiveHintPopup
from .settings_integration import install_settings_agents_button

__all__ = [
    "AgentProactiveHintPopup",
    "install_settings_agents_button",
]
