"""Typed view-model for the general settings tab."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from gui.settings_schema import GUI_USER_DEFAULTS
from settings_core.stores import get_nested


def _default(key: str) -> Any:
    return get_nested(GUI_USER_DEFAULTS, key)


def _normalize_theme(value: Any) -> str:
    theme = str(value or _default("ui.theme")).strip().lower()
    if theme in {"system", "light", "dark"}:
        return theme
    return str(_default("ui.theme"))


@dataclass(frozen=True)
class SettingsViewModel:
    theme: str = str(_default("ui.theme"))

    @classmethod
    def load(cls, settings_manager) -> "SettingsViewModel":
        return cls(
            theme=_normalize_theme(
                settings_manager.get_setting(
                    "ui.theme",
                    _default("ui.theme"),
                    expected_type=str,
                )
            ),
        )

    def with_theme(self, theme: str) -> "SettingsViewModel":
        return replace(self, theme=_normalize_theme(theme))

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "ui": {
                "theme": self.theme,
            },
        }

    def persist(self, settings_manager) -> None:
        settings_manager.set_setting("ui.theme", self.theme)


def persist_simplified_mode(settings_manager, enabled: bool) -> None:
    """Save the interaction-mode preference; the reader normalizes its value."""
    settings_manager.set_setting("general.simplified_mode", bool(enabled))
