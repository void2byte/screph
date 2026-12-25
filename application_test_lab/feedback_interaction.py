"""Real Qt inputs and direct paint timing for the feedback journey."""

from time import perf_counter

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


class PaintProbe(QObject):
    def __init__(self, widget, performance, budget, parent):
        super().__init__(parent)
        self.widget, self.performance, self.budget = widget, performance, budget
        self.started = None
        self.samples = []
        widget.installEventFilter(self)

    def arm(self):
        self.started = perf_counter()
        self.widget.update()

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Paint and self.started is not None:
            elapsed = (perf_counter() - self.started) * 1000
            self.started = None
            self.samples.append(elapsed)
            self.performance.observe("feedback.repaint", elapsed, budget=self.budget)
        return False

    def close(self):
        if isValid(self.widget):
            self.widget.removeEventFilter(self)


def click(run, widget, *, position=None):
    window = widget.window()
    reveal = getattr(window, "ensure_control_visible", None)
    if callable(reveal):
        reveal(widget)
    started = perf_counter()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton,
                     pos=position if position is not None else widget.rect().center(), delay=1)
    elapsed = (perf_counter() - started) * 1000
    run.performance.observe("feedback.input", elapsed, budget=run.parameters["latency_budget_ms"])


def choose_at(run, window, widget, position, *, owner=None, key=None):
    window.raise_()
    window.activateWindow()
    window._feedback_binding.attach_action.trigger()
    picker = window._feedback_binding.workspace.picker
    run.check("Начало выбора", "selecting", picker.state, matches=picker.state == "selecting")
    # Deliver only to this managed Qt owner, without moving the OS cursor.
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), widget.mapToGlobal(position),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)
    if owner is not None or key is not None:
        index = next((index for index, candidate in enumerate(picker._candidates)
                      if (owner is None or getattr(getattr(candidate, "target", None), "owner", None) == owner)
                      and (key is None or getattr(candidate, "key", None) == key)), None)
        if index is None:
            raise AssertionError("The live picker did not offer the requested exact owner")
        picker._panel.candidates.setCurrentIndex(index)
    click(run, widget, position=position)
    if len(picker.observations) != 1:
        raise AssertionError("The real pointer gesture did not capture one observation")
    chosen = picker.observations[0]
    click(run, picker._panel.done_button)
    if picker.state != "idle":
        raise AssertionError("The Done button did not finish the picker")
    return chosen
