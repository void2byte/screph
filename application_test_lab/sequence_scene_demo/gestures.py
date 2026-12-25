"""Native dialogs and numeric gestures on the shared demonstration clock."""
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit
from shiboken6 import isValid

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl

from ..guided_tour.video_import import _ModalClick


def enter_number(ex, control, value):
    spin = control.primary_widget() if isinstance(control, NumericParamControl) else control
    field = spin.findChild(QLineEdit)
    if field is None:
        raise RuntimeError("Native numeric control has no editor")
    yield from ex.presentation.click(field)
    QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(field, spin.textFromValue(value))
    QTest.keyClick(field, Qt.Key.Key_Tab)
    yield ex.wait(lambda: control.value() == value, "Числовое поле приняло значение", 5)


def plot_frame_point(plot, frame):
    """Ask the native view for its current marker position."""
    return plot.point_for_frame(frame).toPoint()


def click_plot_frame(ex, plot, frame):
    # The click starts an asynchronous result refresh. The shared cursor may
    # retain this target during feedback, after the plot series has been cleared.
    point = plot_frame_point(plot, frame)
    yield from ex.presentation.click(plot, position=lambda: point)


class _ModalGestures(QObject):
    def __init__(self, ex):
        super().__init__(ex)
        self.ex, self.clock = ex, ex.clock

    def _click_widget(self, widget, *, feedback=True):
        for wait in self.ex.presentation.click(widget, feedback=feedback):
            yield wait.predicate, wait.label, wait.deadline


class NativeDialogs(QObject):
    """Observe expected real dialogs; _ModalClick owns nested modal gestures."""
    def __init__(self, ex):
        super().__init__(ex)
        self.ex, self.t = ex, _ModalGestures(ex)
        self.expecting = self.seen = None
        self.error = ""
        self.dialogs, self.clicks = [], []
        QApplication.instance().installEventFilter(self)
        ex.defer(self.close)

    def eventFilter(self, widget, event):
        if self.expecting and event.type() == QEvent.Type.Show:
            kind, parent = self.expecting
            if isinstance(widget, kind) and widget.parentWidget() is parent:
                self.seen, self.expecting = widget, None
                self.dialogs.append(widget)
                self.ex.context.dialog_guard.defer_dialog(widget, 180)
        return False

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self, error):
        self.error = str(error)
        self.ex.set_host(self.ex.selector)
        for dialog in reversed(self.dialogs):
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def open(self, button, kind, parent):
        yield from self.ex.presentation.point(button)
        self.expecting, self.seen = (kind, parent), None
        click = _ModalClick(self, button)
        self.clicks.append(click)
        yield self.ex.wait(lambda: self.error or self.seen is not None, "Открыт ожидаемый диалог", 15)
        self.check()
        self.ex.set_host(self.seen)
        return self.seen, click

    def finish(self, dialog, standard_button, next_host, click):
        box = dialog.findChild(QDialogButtonBox)
        button = box.button(standard_button) if box is not None else None
        if button is None:
            raise RuntimeError("Native dialog has no requested button")
        yield from self.finish_button(button, next_host, click)

    def finish_button(self, button, next_host, click):
        connection = button.clicked.connect(lambda: self.ex.set_host(next_host), Qt.ConnectionType.DirectConnection)
        try:
            yield from self.ex.presentation.click(button)
        finally:
            QObject.disconnect(connection)
        yield self.ex.wait(lambda: self.error or click.done, "Диалог завершил действие", 90)
        self.check()

    def paths(self, chooser, paths):
        field = chooser.findChild(QLineEdit, "fileNameEdit")
        if field is None:
            raise RuntimeError("Test Lab requires the existing Qt file chooser")
        yield from self.ex.presentation.click(field)
        field.selectAll()
        # Unicode paths go through the native edit, not a filesystem/import API.
        field.insert(" ".join(f'"{Path(path).as_posix()}"' for path in paths))
        if tuple(Path(path).resolve() for path in chooser.selectedFiles()) != tuple(Path(path).resolve() for path in paths):
            raise AssertionError("Native file chooser selected different inputs")

    def close(self):
        QApplication.instance().removeEventFilter(self)
        for click in self.clicks:
            click.stop()
        self.ex.set_host(self.ex.selector)
        for dialog in reversed(self.dialogs):
            if isValid(dialog):
                if dialog.isVisible():
                    dialog.reject()
                self.ex.context.dialog_guard.release_dialog(dialog)
