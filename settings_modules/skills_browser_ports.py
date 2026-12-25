"""Subject parts of the shared skills browser: mode names and one settings history event."""

from __future__ import annotations

from screen_selector.program_mode_presentation import program_mode_display_name
from ui_common.agent_skills_view import SkillsBrowserPorts

from .change_history import user_settings_change


def skills_browser_ports() -> SkillsBrowserPorts:
    return SkillsBrowserPorts(mode_label=program_mode_display_name, change_scope=user_settings_change)
