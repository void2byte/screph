"""Finite tray command metadata; importing it starts no hooks or controllers."""

from PySide6.QtCore import QCoreApplication

from ui_common.shortcut_service import ShortcutDefinition
from .hotkey_protocol import HOTKEY_MAPPING


GLOBAL_ACTION_DEFAULTS = {
    "tray.screenshot": "Ctrl+Alt+S",
    "tray.record": "Ctrl+Alt+R",
    "tray.pause": "Ctrl+Alt+P",
    "tray.stop": "",
    "tray.open_workspace": "",
    "tray.settings": "",
}


def definitions():
    return tuple(
        ShortcutDefinition(action, default, ("global",),
                           supported_sequences=tuple(HOTKEY_MAPPING))
        for action, default in GLOBAL_ACTION_DEFAULTS.items()
    )


def command_labels():
    return {
        "tray.screenshot": QCoreApplication.translate(
            "TrayShortcuts", "Снимок экрана: область, окно или экран"),
        "tray.record": QCoreApplication.translate("TrayShortcuts", "Начать / приостановить / продолжить запись"),
        "tray.pause": QCoreApplication.translate("TrayShortcuts", "Приостановить / продолжить запись"),
        "tray.stop": QCoreApplication.translate("TrayShortcuts", "Остановить запись"),
        "tray.open_workspace": QCoreApplication.translate("TrayShortcuts", "Открыть рабочее окно"),
        "tray.settings": QCoreApplication.translate("TrayShortcuts", "Открыть настройки трея"),
    }
