"""Compose Selector commands into one service per SettingsManager.

The neutral service and settings provider stay in ui_common. This module
constructs no window and never imports the settings editor.
"""

from ui_common.shortcut_service import ShortcutService
from ui_common import feedback_shortcuts
from screen_selector.tray import shortcut_definitions as global_shortcuts
from . import shortcut_definitions as selector


class _DefaultSettings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default

    def set_setting(self, _key, _value):
        return False


def get_shortcut_service(settings_manager):
    # The application explicitly shares its SettingsManager with both root
    # settings and Selector. Keep the service there, not in a process singleton
    # that could accidentally bind a second profile or a test's file.
    if settings_manager is None:
        return ShortcutService(
            _DefaultSettings(),
            (*selector.definitions(), *feedback_shortcuts.definitions(), *global_shortcuts.definitions()),
            reserved=selector.reserved_definitions(),
        )
    service = getattr(settings_manager, "_keyboard_shortcut_service", None)
    if service is None:
        service = ShortcutService(
            settings_manager,
            (*selector.definitions(), *feedback_shortcuts.definitions(), *global_shortcuts.definitions()),
            reserved=selector.reserved_definitions(),
        )
        settings_manager._keyboard_shortcut_service = service
    return service
