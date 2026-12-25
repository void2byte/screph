"""Bounded presentation ownership without replacing a user's document session."""
from contextlib import contextmanager
from contextvars import ContextVar

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


_scripted_key_dispatch = ContextVar("screph_demo_key_dispatch", default=None)


@contextmanager
def scripted_key_dispatch(target, key, modifiers):
    """Admit only this synchronous key dispatch, never the following hold/wait."""
    token = _scripted_key_dispatch.set((target, key, modifiers))
    try:
        yield
    finally:
        _scripted_key_dispatch.reset(token)


def _is_scripted_key(watched, event):
    dispatch = _scripted_key_dispatch.get()
    return (dispatch is not None
            # Escape propagates from a combo's view to its native popup.
            # Only that receiver ancestry in the same window may handle it.
            and (watched is dispatch[0] or watched.isAncestorOf(dispatch[0]))
            and watched.window() is dispatch[0].window()
            and event.type() in {QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride}
            and event.key() == dispatch[1] and event.modifiers() == dispatch[2])


class BorrowedWindows(QObject):
    """Preserve window state and intercept input only in borrowed application windows."""

    def __init__(self, windows, cancel, parent=None):
        super().__init__(parent)
        self.windows = tuple(windows)
        self.cancel = cancel
        self._closed = False
        self._focus = QApplication.focusWidget()
        self._active = QApplication.activeWindow()
        self._states = [(w, w.isVisible(), w.saveGeometry(), w.windowState()) for w in self.windows]
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if self._closed or not isinstance(event, QEvent) or not isinstance(watched, QWidget):
            return False
        window = watched.window()
        owner = window
        while owner is not None and owner not in self.windows:
            owner = owner.parentWidget()
        if owner is None:
            return False
        # Owned combo popups are top-level Qt windows too. Protect their choices
        # while still admitting the exact press/release sent by the presenter.
        if _is_scripted_key(watched, event):
            return False
        kind = event.type()
        if kind == QEvent.Type.ShortcutOverride:
            # Consuming the event alone leaves it ignored, allowing Qt to
            # activate the document's shortcuts before KeyPress is delivered.
            event.accept()
            return True
        # Presentation controls stay operable even when parented to the host.
        owner = watched
        while owner is not None:
            if owner.objectName() in {"ScrephTourOverlay", "demoIntroductionDialog", "demoErrorDialog"}:
                return False
            if owner is window:
                break
            owner = owner.parentWidget()
        if kind == QEvent.Type.Close and watched is window and window in self.windows:
            event.ignore()
            self.cancel()
            return True
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel()
            return True
        return kind in {
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel,
            QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.Shortcut,
            QEvent.Type.ShortcutOverride, QEvent.Type.InputMethod,
            QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop,
            QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd,
        }

    def close(self):
        if self._closed:
            return
        self._closed = True
        QApplication.instance().removeEventFilter(self)
        for window, visible, geometry, state in self._states:
            if isValid(window):
                window.restoreGeometry(geometry)
                window.setWindowState(state)
                window.setVisible(visible)
        if self._active is not None and isValid(self._active) and self._active.isVisible():
            self._active.raise_()
            self._active.activateWindow()
        if self._focus is not None and isValid(self._focus) and self._focus.isVisible():
            self._focus.setFocus()
