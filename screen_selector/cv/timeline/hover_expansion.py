"""Hover disclosure that survives drags, editing and timeline popups."""
from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit


class TimelineHoverExpansion(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.enabled = False
        self.expanded = True
        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.setInterval(500)
        self._expand_timer.timeout.connect(self._expand_if_hovered)
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.setInterval(180)
        self._collapse_timer.timeout.connect(self._collapse_if_idle)

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled != self.enabled:
            self.enabled = enabled
            if enabled:
                self.owner.installEventFilter(self)
            else:
                self.owner.removeEventFilter(self)
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self.set_expanded(not self.enabled)

    def set_expanded(self, expanded):
        if self.expanded == expanded:
            return
        self.expanded = expanded
        self.owner.set_hover_expanded(expanded)

    def _contains_cursor(self):
        return self.owner.rect().contains(self.owner.mapFromGlobal(QCursor.pos()))

    def _owns_popup(self, popup):
        # QWidget.isAncestorOf stops at a window boundary; QMenu is a window.
        while popup is not None:
            if popup is self.owner:
                return True
            popup = popup.parent()
        return False

    def _expand_if_hovered(self):
        if self.enabled and self.owner.isVisible() and self._contains_cursor():
            self.set_expanded(True)

    def _collapse_if_idle(self):
        if not self.enabled or not self.owner.isVisible():
            return
        if self._contains_cursor():
            return
        popup = QApplication.activePopupWidget()
        focus = QApplication.focusWidget()
        editing_details = (
            isinstance(focus, (QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit))
            and self.owner.selection_list_editor.isAncestorOf(focus)
        )
        if (QApplication.mouseButtons() != Qt.NoButton or editing_details
                or self._owns_popup(popup)):
            self._collapse_timer.start()
            return
        self.set_expanded(False)

    def eventFilter(self, watched, event):
        # Qt can deliver final hide events while Python is clearing a widget
        # cycle. A partially destroyed filter must never touch its children.
        if getattr(self, "enabled", False):
            if event.type() == QEvent.Type.Enter:
                self._collapse_timer.stop()
                if not self.expanded:
                    self._expand_timer.start()
            elif event.type() == QEvent.Type.Leave:
                self._expand_timer.stop()
                self._collapse_timer.start()
            elif event.type() == QEvent.Type.Hide:
                self._expand_timer.stop()
                self._collapse_timer.stop()
                self.set_expanded(False)
        return False

    def close(self):
        self.enabled = False
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self.owner.removeEventFilter(self)
