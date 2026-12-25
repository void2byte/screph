"""Thin coordinator for typed namespace applicators."""

import logging
from typing import Optional

from PySide6.QtCore import QObject, Signal

from .applicators import (
    FileSettingsApplicator,
    HotkeySettingsApplicator,
    NotificationSettingsApplicator,
    SelectorSettingsApplicator,
    VoiceSettingsApplicator,
)

logger = logging.getLogger(__name__)


class SettingsApplicator(QObject):
    """Class for applying settings to application components"""

    hotkeys_changed = Signal(dict)
    voice_settings_changed = Signal(dict)
    ui_settings_changed = Signal(dict)
    notification_settings_changed = Signal(dict)
    file_settings_changed = Signal(dict)

    def __init__(self, settings_manager=None):
        super().__init__()
        if settings_manager is None:
            raise ValueError(
                "SettingsApplicator requires an injected settings_manager from "
                "the host/root component."
            )
        self.settings_manager = settings_manager
        self.hotkey_settings = HotkeySettingsApplicator(settings_manager)
        self.notification_settings = NotificationSettingsApplicator(settings_manager)
        self.selector_settings = SelectorSettingsApplicator(settings_manager)
        self.voice_settings = VoiceSettingsApplicator(settings_manager)
        self.file_settings = FileSettingsApplicator(settings_manager)

    def apply_all_settings(
        self,
        tray_app=None,
        element_selector=None,
        voice_widget=None,
    ):
        if tray_app:
            self.apply_hotkey_settings(tray_app)
            self.apply_notification_settings(tray_app)
        if element_selector:
            self.apply_element_selector_settings(element_selector)
        if voice_widget:
            self.apply_voice_annotation_settings(voice_widget)

    def apply_hotkey_settings(self, tray_app):
        hotkeys = self.hotkey_settings.payload()
        self.hotkeys_changed.emit(hotkeys)
        logger.debug("Hotkey settings applied")

    def apply_element_selector_settings(self, element_selector):
        self.apply_ui_settings(element_selector)
        self.selector_settings.apply_canvas_style(element_selector)
        self.ui_settings_changed.emit(self.selector_settings.element_selector_payload())
        logger.debug("Element selector settings applied")

    def apply_voice_annotation_settings(self, voice_widget):
        voice_settings = self.voice_settings.payload()
        self.voice_settings_changed.emit(voice_settings)

    def apply_notification_settings(self, tray_app):
        notification_settings = self.notification_settings.payload()
        self.notification_settings_changed.emit(notification_settings)
        logger.debug("Notification settings applied")

    def apply_ui_settings(self, element_selector):
        # Compatibility hook in case a direct UI update is needed
        pass

    def get_file_name(self, base_name: str, extension: Optional[str] = None) -> str:
        return self.file_settings.build_file_name(base_name, extension)

    def get_image_save_options(self) -> dict:
        return self.file_settings.image_save_options()
