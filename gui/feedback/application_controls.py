"""Discover application windows without putting feedback code in every owner."""

import weakref
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow
from shiboken6 import isValid

from .header_controls import install_feedback_header


class FeedbackApplicationControls(QObject):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        app = QApplication.instance()
        app.installEventFilter(self)
        for window in app.topLevelWidgets():
            if isinstance(window, QMainWindow):
                self._schedule(window)

    def _schedule(self, window):
        ref = weakref.ref(window)

        def install():
            current = ref()
            if current is not None and isValid(current) and not self.workspace._closed:
                self.install(current)

        # Wait until the window owner has composed its chrome and guards.
        QTimer.singleShot(0, self, install)

    def install(self, window):
        if not window.isWindow() or getattr(window, "_code_feedback_binding", None) is not None:
            return
        try:
            self.workspace.picker.surface_id(window)
        except ValueError:
            self.workspace.register_surface(window, "window:" + uuid4().hex)
        install_feedback_header(window, self.workspace.quick_feedback)

    def eventFilter(self, watched, event):
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        if (not self.workspace._closed and event.type() == QEvent.Type.Show
                and isinstance(watched, QMainWindow) and watched.isWindow()):
            self._schedule(watched)
        return False

    def cleanup(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
