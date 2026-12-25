"""Typed settings view-model for GUI startup and main window state."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from gui.settings_schema import GUI_USER_DEFAULTS
from settings_core.stores import get_nested


def _gui_default(key: str) -> Any:
    return get_nested(GUI_USER_DEFAULTS, key)


def _normalize_last_settings_page(value: Any) -> int:
    try:
        page_idx = int(value)
    except Exception:
        page_idx = int(_gui_default("ui.last_settings_page"))
    return max(0, page_idx)


@dataclass(frozen=True)
class MainWindowSettingsViewModel:
    last_settings_page: int = int(_gui_default("ui.last_settings_page"))
    startup_surface: str = str(_gui_default("main.startup_surface"))

    @classmethod
    def load(cls, settings_manager) -> "MainWindowSettingsViewModel":
        return cls(
            last_settings_page=_normalize_last_settings_page(
                settings_manager.get_setting(
                    "ui.last_settings_page",
                    _gui_default("ui.last_settings_page"),
                    expected_type=int,
                )
            ),
            startup_surface=settings_manager.get_setting(
                "main.startup_surface", _gui_default("main.startup_surface"),
                expected_type=str,
            ),
        )

    def with_last_settings_page(self, page_idx: int) -> "MainWindowSettingsViewModel":
        return replace(
            self,
            last_settings_page=_normalize_last_settings_page(page_idx),
        )

    def persist_last_settings_page(self, settings_manager) -> None:
        settings_manager.set_setting("ui.last_settings_page", self.last_settings_page)
