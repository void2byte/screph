"""Typed namespace applicators for runtime settings consumers."""

from .files import FileSettingsApplicator
from .hotkeys import HotkeySettingsApplicator
from .notifications import NotificationSettingsApplicator
from .selector import SelectorSettingsApplicator
from .voice import VoiceSettingsApplicator

__all__ = [
    "FileSettingsApplicator",
    "HotkeySettingsApplicator",
    "NotificationSettingsApplicator",
    "SelectorSettingsApplicator",
    "VoiceSettingsApplicator",
]
