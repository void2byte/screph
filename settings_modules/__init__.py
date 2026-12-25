"""
Package for working with application settings.
"""

from .settings_manager import SettingsManager
from .settings_applicator import SettingsApplicator
from .hotkey_widget import HotkeyEditor
from .tabs.base_settings_tab import BaseSettingsTab
from .tabs.file_settings_tab import FileSettingsTab

__all__ = [
    "SettingsManager",
    "SettingsApplicator",
    "HotkeyEditor",
    "BaseSettingsTab",
    "FileSettingsTab",
]
