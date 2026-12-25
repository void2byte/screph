"""Typed view-model for the selector UI settings tab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS
from settings_core.stores import get_nested


def _default(key: str) -> Any:
    return get_nested(SELECTOR_USER_DEFAULTS, key)


@dataclass(frozen=True)
class UiSettingsViewModel:
    highlight_color: str = _default("ui.highlight_color")
    selection_border_width: int = _default("ui.selection_border_width")
    auto_save_path: str = _default("ui.auto_save_path")
    remember_last_save_location: bool = _default("ui.remember_last_save_location")
    magnifier_enabled: bool = _default("magnifier.enabled")
    magnifier_relative_zoom: float = _default("magnifier.relative_zoom")
    magnifier_static_zoom_enabled: bool = _default(
        "magnifier.static_zoom_enabled"
    )
    magnifier_static_zoom_factor: float = _default(
        "magnifier.static_zoom_factor"
    )

    @classmethod
    def load(cls, settings_manager) -> "UiSettingsViewModel":
        return cls(
            highlight_color=settings_manager.get_setting(
                "ui.highlight_color",
                _default("ui.highlight_color"),
                expected_type=str,
            ),
            selection_border_width=settings_manager.get_setting(
                "ui.selection_border_width",
                _default("ui.selection_border_width"),
                expected_type=int,
            ),
            auto_save_path=settings_manager.get_setting(
                "ui.auto_save_path",
                _default("ui.auto_save_path"),
                expected_type=str,
            ),
            remember_last_save_location=settings_manager.get_setting(
                "ui.remember_last_save_location",
                _default("ui.remember_last_save_location"),
                expected_type=bool,
            ),
            magnifier_enabled=settings_manager.get_setting(
                "magnifier.enabled",
                _default("magnifier.enabled"),
                expected_type=bool,
            ),
            magnifier_relative_zoom=settings_manager.get_setting(
                "magnifier.relative_zoom",
                _default("magnifier.relative_zoom"),
                expected_type=float,
            ),
            magnifier_static_zoom_enabled=settings_manager.get_setting(
                "magnifier.static_zoom_enabled",
                _default("magnifier.static_zoom_enabled"),
                expected_type=bool,
            ),
            magnifier_static_zoom_factor=settings_manager.get_setting(
                "magnifier.static_zoom_factor",
                _default("magnifier.static_zoom_factor"),
                expected_type=float,
            ),
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "ui": {
                "highlight_color": self.highlight_color,
                "selection_border_width": self.selection_border_width,
                "auto_save_path": self.auto_save_path,
                "remember_last_save_location": self.remember_last_save_location,
            },
            "magnifier": {
                "enabled": self.magnifier_enabled,
                "relative_zoom": self.magnifier_relative_zoom,
                "static_zoom_enabled": self.magnifier_static_zoom_enabled,
                "static_zoom_factor": self.magnifier_static_zoom_factor,
            },
        }
