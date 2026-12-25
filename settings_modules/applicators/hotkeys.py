"""Hotkey namespace applicator."""

from typing import TypedDict

from .settings_access import load_applicator_setting


class HotkeySettingsPayload(TypedDict):
    start_selection: str
    minimize_dialog: str


class HotkeySettingsApplicator:
    def __init__(self, settings_manager):
        self.settings_manager = settings_manager

    def _get(self, key: str, default: str) -> str:
        return str(
            load_applicator_setting(
                self.settings_manager,
                key,
                default,
                expected_type=str,
                context="HotkeySettingsApplicator",
            )
        )

    def payload(self) -> HotkeySettingsPayload:
        return {
            "start_selection": self._get(
                "hotkeys.start_selection",
                "Ctrl+Alt+S",
            ),
            "minimize_dialog": self._get(
                "hotkeys.minimize_dialog",
                "S",
            ),
        }
