"""Notifications namespace applicator."""

from typing import TypedDict

from .settings_access import load_applicator_setting


class NotificationSettingsPayload(TypedDict):
    show_on_startup: bool
    show_on_capture: bool
    show_on_save: bool


class NotificationSettingsApplicator:
    def __init__(self, settings_manager):
        self.settings_manager = settings_manager

    def _get(self, key: str, default: bool) -> bool:
        return bool(
            load_applicator_setting(
                self.settings_manager,
                key,
                default,
                expected_type=bool,
                context="NotificationSettingsApplicator",
            )
        )

    def payload(self) -> NotificationSettingsPayload:
        return {
            "show_on_startup": self._get(
                "notifications.show_on_startup",
                True,
            ),
            "show_on_capture": self._get(
                "notifications.show_on_capture",
                True,
            ),
            "show_on_save": self._get(
                "notifications.show_on_save",
                True,
            ),
        }
