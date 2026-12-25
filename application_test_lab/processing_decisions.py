"""Bounded, visible answers to the processing replacement confirmation."""
from contextlib import contextmanager

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


@contextmanager
def confirm_replacement(presenter):
    """Install before the picker release, which enters the modal event loop."""
    execution = getattr(presenter, "ex", presenter)
    host = presenter.host
    guard = execution.context.dialog_guard
    timer = QTimer(host)
    timer.setInterval(25)
    responses, pending = [], []

    def later(seconds, callback):
        response = QTimer(host)
        response.setSingleShot(True)
        response.timeout.connect(callback)
        responses.append(response)
        response.start(max(1, round(seconds * 1000)))

    def inspect():
        box = QApplication.activeModalWidget()
        if (pending or box is None or box.objectName() != "cvMethodReplacementDialog"
                or box.parentWidget() is None
                or not (box.parentWidget() is host or host.isAncestorOf(box.parentWidget()))):
            return
        pending.append(box)
        guard.defer_dialog(box, 30)
        presenter.set_host(box)
        timing = presenter.timing
        checkbox = box.checkBox()
        travel = presenter.cursor.point(lambda: checkbox, round(timing.pointer_move * 1000),
                                        reduced_motion=presenter.cursor.reduced_motion) / 1000

        def point_accept():
            if not isValid(box) or not box.isVisible():
                return
            presenter.cursor.finish_point()
            button = box.replace_button
            travel = presenter.cursor.point(lambda: button, round(timing.pointer_move * 1000),
                                            reduced_motion=presenter.cursor.reduced_motion) / 1000

            def answer():
                if not isValid(box) or not box.isVisible():
                    return
                presenter.cursor.finish_point()
                presenter.set_host(host)
                if execution.cancel_requested or execution.done:
                    box.reject()
                else:
                    presenter.cursor.click_pulse()
                    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                guard.release_dialog(box)

            later(travel + timing.before_click, answer)

        later(travel + timing.feedback, point_accept)

    timer.timeout.connect(inspect)
    timer.start()
    try:
        yield
    finally:
        timer.stop()
        timer.deleteLater()
        for response in responses:
            response.stop()
            response.deleteLater()
        for box in pending:
            if isValid(box):
                if box.isVisible():
                    box.reject()
                guard.release_dialog(box)
        presenter.set_host(host)
