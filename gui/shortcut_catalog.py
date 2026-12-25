"""GUI projection of Selector command metadata for the hotkeys settings page."""

from PySide6.QtCore import QCoreApplication
from screen_selector.selector.ui.tools import shortcut_definitions as selector
from ui_common import feedback_shortcuts
from screen_selector.tray import shortcut_definitions as global_shortcuts


def shortcut_rows():
    from gui.hotkeys_editor import ShortcutRow

    labels = selector.command_labels()
    groups = (
        (
            "canvas.intent.",
            QCoreApplication.translate(
                "SelectorShortcuts", "Canvas · Назначение объекта"
            ),
        ),
        (
            "canvas.shape.",
            QCoreApplication.translate("SelectorShortcuts", "Canvas · Форма"),
        ),
        (
            "canvas.",
            QCoreApplication.translate(
                "SelectorShortcuts", "Canvas · Инструменты и палитра"
            ),
        ),
        ("project.", QCoreApplication.translate("SelectorShortcuts", "Проект")),
        ("selector.", QCoreApplication.translate("SelectorShortcuts", "Окно и панели")),
    )
    selector_rows = tuple(
        ShortcutRow(
            item.action_id,
            next(
                label for prefix, label in groups if item.action_id.startswith(prefix)
            ),
            labels[item.action_id],
            (
                QCoreApplication.translate("SelectorShortcuts", "Холст и его палитра")
                if item.action_id.startswith("canvas.")
                else QCoreApplication.translate("SelectorShortcuts", "Окно Selector")
            ),
            item.default,
        )
        for item in selector.definitions()
    )
    return selector_rows + tuple(
        ShortcutRow(
            item.action_id,
            QCoreApplication.translate("TrayShortcuts", "Глобальные"),
            global_shortcuts.command_labels()[item.action_id],
            QCoreApplication.translate("TrayShortcuts", "Во всех приложениях"),
            item.default,
            scope="global",
            supported_sequences=item.supported_sequences,
        )
        for item in global_shortcuts.definitions()
    ) + tuple(
        ShortcutRow(
            item.action_id,
            QCoreApplication.translate("FeedbackCommands", "Обратная связь"),
            feedback_shortcuts.command_labels()[item.action_id],
            QCoreApplication.translate("FeedbackCommands", "Окна Screph"),
            item.default,
        )
        for item in feedback_shortcuts.definitions()
    )


def reserved_labels():
    label = QCoreApplication.translate(
        "SelectorShortcuts", "Ввод текста, жест Canvas или фиксированная команда"
    )
    return {item.action_id: label for item in selector.reserved_definitions()}
