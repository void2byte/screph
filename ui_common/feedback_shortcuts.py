"""Feedback command metadata; no window or subsystem imports."""

from PySide6.QtCore import QCoreApplication
from ui_common.shortcut_service import ShortcutDefinition

ATTACH_CONTEXT = "feedback.attach_context"


def definitions():
    return (ShortcutDefinition(ATTACH_CONTEXT, "Ctrl+Alt+F", ("application",)),)


def command_labels():
    return {ATTACH_CONTEXT: QCoreApplication.translate("FeedbackCommands", "Приложить объекты")}
