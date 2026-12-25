"""Expected graph dialogs opened with the existing cooperative modal gesture."""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from ..guided_tour.video_import import _ModalClick


class _GestureOwner(QObject):
    def __init__(self, session, position):
        super().__init__(session.ex)
        self.session, self.clock, self.position = session, session.ex.clock, position

    def _click_widget(self, widget, *, feedback=True):
        for wait in self.session.actions.click(widget, position=self.position, feedback=feedback):
            yield wait.predicate, wait.label, wait.deadline


class GraphDialogs(QObject):
    def __init__(self, ex, actions):
        super().__init__(ex)
        self.ex, self.actions = ex, actions
        self.expected = self.seen = None
        self.dialogs, self.clicks = [], []
        self.return_hosts = {}
        self.error = ""
        QApplication.instance().installEventFilter(self)
        ex.defer(self.close)

    def eventFilter(self, widget, event):
        if (event.type() == QEvent.Type.Hide and widget is getattr(self.ex, "host", None)
                and widget in self.return_hosts):
            host = self.return_hosts[widget]
            if isValid(host) and host.isVisible():
                # Hide is synchronous with the close action. The recorder's
                # next timer tick must already belong to the visible parent.
                self.ex.set_host(host)
        if (self.expected is not None and isinstance(event, QEvent) and isValid(event)
                and event.type() == QEvent.Type.Show):
            kind, parent = self.expected
            if isinstance(widget, kind) and widget.parentWidget() is parent:
                self.expected, self.seen = None, widget
                self.dialogs.append(widget)
                self.track_return(widget, self.ex.host)
                self.ex.context.dialog_guard.defer_dialog(widget, 180)
        return False

    def track_return(self, window, host):
        self.return_hosts[window] = host

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self, error):
        self.error = str(error)
        for dialog in reversed(self.dialogs):
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def open(self, widget, kind, parent, *, position=None):
        self.check()
        if self.expected is not None:
            raise RuntimeError("Another graph dialog is still opening")
        self.expected, self.seen = (kind, parent), None
        self.t = _GestureOwner(self, position)
        click = _ModalClick(self, widget, feedback=False)
        self.clicks.append(click)
        yield self.ex.wait(lambda: bool(self.error) or self.seen is not None,
                           "Открыто окно " + kind.__name__, 15)
        self.check()
        dialog = self.seen
        self.ex.set_host(dialog)
        dialog.raise_()
        dialog.activateWindow()
        yield self.ex.wait(lambda: dialog.isVisible() and dialog.isActiveWindow()
                           and not dialog.visibleRegion().isEmpty(),
                           "Окно готово к вводу", 8)
        return dialog

    def accept(self, dialog, button, host):
        self.track_return(dialog, host)
        yield from self.actions.click(button, feedback=False)
        yield self.ex.wait(lambda: not isValid(dialog) or not dialog.isVisible(), "Окно закрыто", 8)
        self.ex.set_host(host)
        self.check()

    def close(self):
        QApplication.instance().removeEventFilter(self)
        for click in self.clicks:
            click.stop()
        for dialog in reversed(self.dialogs):
            if isValid(dialog):
                self.ex.context.dialog_guard.release_dialog(dialog)
                if dialog.isVisible():
                    dialog.reject()
        self.dialogs.clear()
        self.return_hosts.clear()
