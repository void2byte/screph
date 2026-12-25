"""Temporarily quiet incidental UI hints while a film explains its results."""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QToolTip, QWidget
from shiboken6 import isValid


class FilmPresentationScope(QObject):
    def __init__(self, ex):
        super().__init__(ex.selector)
        self.ex = ex
        self.view = ex.selector.active_canvas_view
        self.original_hints = self.view.cursor_hints_enabled
        self.frame_hint = self.view.frame_action_hint
        self.frame_hint_visible = self.frame_hint.isVisible()
        self.closed = False
        self.app = QApplication.instance()
        ex.audit.watch("film_canvas_cursor_hints", lambda: self.view.cursor_hints_enabled)
        self.view.set_cursor_hints_enabled(False)
        self.app.installEventFilter(self)
        self.frame_hint.hide()
        QToolTip.hideText()
        ex.defer(self.close)
        ex.final_evidence["film_incidental_hints_suppressed"] = True

    def eventFilter(self, watched, event):
        if not self.closed and watched is self.frame_hint and event.type() == QEvent.Type.Show:
            # FrameActionHint is a Canvas label, not a Qt tooltip. Its owner
            # refreshes it during selection, so a one-time hide is insufficient.
            watched.hide()
            return True
        if (not self.closed and event.type() == QEvent.Type.ToolTip
                and isinstance(watched, QWidget)):
            for root in (self.ex.selector, self.ex.host):
                if isValid(root) and (watched is root or root.isAncestorOf(watched)):
                    QToolTip.hideText()
                    return True
        return False

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.app.removeEventFilter(self)
        QToolTip.hideText()
        if isValid(self.view):
            self.view.set_cursor_hints_enabled(self.original_hints)
        if isValid(self.frame_hint):
            self.frame_hint.setVisible(self.frame_hint_visible)
        self.deleteLater()
