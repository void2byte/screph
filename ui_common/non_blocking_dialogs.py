"""Helpers for modeless Qt dialogs that must not pause application startup."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QMessageBox,
    QWidget,
)

logger = logging.getLogger(__name__)


DialogFinishedCallback = Callable[[int], None]
MessageBoxButtonCallback = Callable[[QMessageBox.StandardButton], None]


def show_non_blocking_dialog(
    dialog: QDialog,
    *,
    owner=None,
    on_finished: DialogFinishedCallback | None = None,
) -> QDialog:
    """Show ``dialog`` without entering a nested event loop or blocking its owner."""

    app = QApplication.instance()
    if app is not None and app.property("screph.test_mode") and isinstance(dialog, QMessageBox):
        # Native Windows message helpers can remain modal despite Qt NonModal.
        dialog.setOption(QMessageBox.Option.DontUseNativeDialog, True)
    if dialog.parent() is None and isinstance(owner, QWidget):
        dialog.setParent(owner, dialog.windowFlags())
    # QMessageBox.setWindowModality resets custom window flags on Windows.
    # Preserve the caller's no-focus/tool hints before the first show.
    window_flags = dialog.windowFlags()
    dialog.setWindowModality(Qt.WindowModality.NonModal)
    dialog.setModal(False)
    dialog.setWindowFlags(window_flags)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

    lifetime_owner = owner
    if lifetime_owner is None:
        lifetime_owner = dialog.parent()
    if lifetime_owner is None:
        lifetime_owner = QApplication.instance()
    if lifetime_owner is None:
        lifetime_owner = dialog
    dialogs = getattr(lifetime_owner, "_non_blocking_dialogs", None)
    if dialogs is None:
        dialogs = set()
        setattr(lifetime_owner, "_non_blocking_dialogs", dialogs)
    dialogs.add(dialog)

    def finish(result: int) -> None:
        try:
            if on_finished is not None:
                on_finished(result)
        finally:
            dialogs.discard(dialog)

    dialog.finished.connect(finish)
    dialog.destroyed.connect(lambda *_args: dialogs.discard(dialog))
    dialog.show()
    return dialog


def show_non_blocking_message_box(
    parent,
    *,
    icon: QMessageBox.Icon,
    title: str,
    text: str,
    informative_text: str = "",
    detailed_text: str = "",
    buttons: QMessageBox.StandardButtons = QMessageBox.StandardButton.Close,
    default_button: QMessageBox.StandardButton = QMessageBox.StandardButton.NoButton,
    on_button: MessageBoxButtonCallback | None = None,
) -> QMessageBox:
    """Show a modeless message box and report the selected standard button."""

    qt_parent = parent if isinstance(parent, QWidget) else None
    dialog = QMessageBox(qt_parent)
    dialog.setIcon(icon)
    dialog.setWindowTitle(title)
    dialog.setText(text)
    if informative_text:
        dialog.setInformativeText(informative_text)
    if detailed_text:
        dialog.setDetailedText(detailed_text)
    dialog.setStandardButtons(buttons)
    if default_button != QMessageBox.StandardButton.NoButton:
        dialog.setDefaultButton(default_button)

    def finished(_result: int) -> None:
        if on_button is None:
            return
        clicked = dialog.clickedButton()
        button = (
            dialog.standardButton(clicked)
            if clicked is not None
            else QMessageBox.StandardButton.NoButton
        )
        on_button(button)

    show_non_blocking_dialog(
        dialog,
        owner=parent,
        on_finished=finished,
    )
    return dialog


def show_non_blocking_action_message(
    dialog: QMessageBox,
    actions: Mapping[QAbstractButton, Callable[[], None]],
    *,
    owner=None,
) -> QMessageBox:
    """Report a recoverable error with optional help/settings actions.

    Closing the message does nothing. The failed operation has already stopped;
    only an explicit button click invokes its corresponding follow-up action.
    """
    callbacks = dict(actions)

    def finished(_result: int) -> None:
        callback = callbacks.get(dialog.clickedButton())
        if callback is not None:
            try:
                callback()
            except Exception:
                logger.exception("Failed to perform notification action")

    show_non_blocking_dialog(dialog, owner=owner, on_finished=finished)
    return dialog


__all__ = [
    "show_non_blocking_dialog",
    "show_non_blocking_message_box",
    "show_non_blocking_action_message",
]
