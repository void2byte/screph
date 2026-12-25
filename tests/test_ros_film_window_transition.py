"""A native close must not leave the running movie timer on a hidden host."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QPushButton, QVBoxLayout, QWidget

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.ros_film.window_transition import close_recorded_window


@pytest.mark.parametrize("guarded", [False, True])
def test_timer_capture_survives_native_close_and_next_scene(qtbot, tmp_path, guarded):
    selector = QWidget()
    selector.resize(160, 100)
    dialog = QDialog(selector)
    button = QPushButton("Close", dialog)
    QVBoxLayout(dialog).addWidget(button)
    for widget in (selector, dialog):
        qtbot.addWidget(widget)
        widget.show()
    button.clicked.connect(dialog.close)
    ex = QObject()
    ex.output, ex.host, ex.selector = tmp_path, dialog, selector
    ex.clock = ActiveClock()
    ex.set_host = lambda host: setattr(ex, "host", host)

    def native_click(target, *, feedback=False):
        assert feedback is False
        QTest.mousePress(target, Qt.MouseButton.LeftButton)
        yield None
        QTest.mouseRelease(target, Qt.MouseButton.LeftButton)

    ex.presentation = SimpleNamespace(click=native_click)
    recording = TourRecording(ex, video=True, viewport=(160, 100), fps=50)
    recording.start_step({"id": "options"}, "", record=True)
    flow = close_recorded_window(ex, button) if guarded else native_click(button)
    next(flow)
    # A later native slot enters an event loop before mouseRelease returns.
    # This falsifies a delayed host transfer after the gesture generator.
    nested = button.clicked.connect(lambda: QTest.qWait(100))
    try:
        with pytest.raises(StopIteration):
            next(flow)
        assert not dialog.isVisible()
        if not guarded:
            assert "скрыто" in recording.error
            assert not recording.timer.isActive()
            return
        recording.check()
        assert ex.host is selector and recording.timer.isActive()
        assert any(row["host"] == "QWidget" for row in recording.frames)
        recording.start_step({"id": "next"}, "", record=True)
        first = len(recording.frames)
        selector.setStyleSheet("background: rgb(240, 30, 20)")
        qtbot.waitUntil(lambda: len(recording.frames) > first, timeout=2000)
        recording.check()
        assert recording.timer.isActive()
        # The temporary clicked connection is disconnected after the gesture.
        QObject.disconnect(nested)
        ex.host = dialog
        button.clicked.emit()
        assert ex.host is dialog
        ex.host = selector
    finally:
        if guarded:
            # No timer tick may observe the deliberately reassigned host above.
            ex.host = selector
        if guarded:
            recording.close()
        else:
            with pytest.raises(RuntimeError, match="скрыто"):
                recording.close()
