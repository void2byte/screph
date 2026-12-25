"""Qt-free preference contract shared by the tray and its settings page."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

QUICK_ACTION_IDS = (
    "projects", "learning", "agent", "code", "automation", "voice",
    "components", "documentation", "recognition",
)
MAX_QUICK_ACTIONS = 6

TRAY_PREFERENCE_DEFAULTS: dict[str, Any] = {
    "tray.primary_action": "open_workspace",
    "tray.middle_action": "none",
    "tray.menu_profile": "compact",
    "tray.quick_actions": ["projects", "learning", "agent"],
    "tray.status_icon_enabled": True,
    "tray.show_project_name": False,
    "tray.recent_projects_enabled": False,
    "tray.recent_projects_limit": 5,
    "main.startup_surface": "both",
    # The user closes one of the two windows of a process while the other is open.
    "main.paired_window_close": "ask",
    "notifications.tray_mode": "selected",
    "notifications.only_when_hidden": True,
    "notifications.show_on_recording": True,
    "notifications.show_on_updates": True,
}

TRAY_PREFERENCE_CHOICES = {
    "tray.primary_action": ("open_workspace", "open_settings"),
    "tray.middle_action": ("none", "open_workspace", "open_settings"),
    "tray.menu_profile": ("compact", "extended"),
    "main.startup_surface": ("both", "workspace", "settings", "tray"),
    "main.paired_window_close": ("ask", "both", "single"),
    "notifications.tray_mode": ("selected", "attention"),
}


def valid_quick_actions(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= MAX_QUICK_ACTIONS
        and all(isinstance(item, str) and item in QUICK_ACTION_IDS for item in value)
        and len(value) == len(set(value))
    )


def valid_recent_projects_limit(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5


TRAY_PREFERENCE_VALIDATORS = {
    "tray.quick_actions": valid_quick_actions,
    "tray.recent_projects_limit": valid_recent_projects_limit,
}


def preference_defaults() -> dict[str, Any]:
    """Return independent mutable defaults, never a shared menu list."""
    return deepcopy(TRAY_PREFERENCE_DEFAULTS)


def nested_preferences(values: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in values.items():
        target = result
        segments = key.split(".")
        for segment in segments[:-1]:
            target = target.setdefault(segment, {})
        target[segments[-1]] = deepcopy(value)
    return result
