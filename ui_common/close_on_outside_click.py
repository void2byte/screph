"""Reusable close-on-outside-click behavior for non-modal tool dialogs."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from shiboken6 import isValid


class CloseOnOutsideClickFilter(QObject):
    """Close a visible dialog when the user interacts outside its widget tree."""

    def __init__(self, dialog: QDialog) -> None:
        super().__init__(dialog)
        self._dialog: QDialog | None = dialog
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        dialog.destroyed.connect(self._detach)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        dialog = self._dialog
        if dialog is None or not isValid(dialog) or not dialog.isVisible():
            return False
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonPress:
            target = watched if isinstance(watched, QWidget) else None
            if target is None:
                target = QApplication.widgetAt(QCursor.pos())
            if self._belongs_to_dialog(target):
                return False
            QTimer.singleShot(0, self._close_if_visible)
        return False

    def _close_if_visible(self) -> None:
        dialog = self._dialog
        if dialog is not None and isValid(dialog) and dialog.isVisible():
            dialog.close()

    def _belongs_to_dialog(self, widget: QWidget | None) -> bool:
        current = widget
        while current is not None:
            if current is self._dialog:
                return True
            current = current.parentWidget()
        return False

    def _detach(self, *_args) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._dialog = None


def install_close_on_outside_click(dialog: QDialog) -> CloseOnOutsideClickFilter:
    """Install and retain the filter through Qt parent ownership."""

    existing = getattr(dialog, "_close_on_outside_click_filter", None)
    if isinstance(existing, CloseOnOutsideClickFilter):
        return existing
    behavior = CloseOnOutsideClickFilter(dialog)
    dialog._close_on_outside_click_filter = behavior
    return behavior
