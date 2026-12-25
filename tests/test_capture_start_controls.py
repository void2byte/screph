import pytest
from PySide6.QtCore import Qt

from screen_selector.capture.ui.capture_timeline_record_bar import CaptureTimelineRecordBar
from screen_selector.cv.timeline.transport_bar import TransportBar


@pytest.mark.parametrize("kind", ["capture", "timeline"])
def test_starting_capture_can_be_cancelled_but_not_started_twice(qtbot, kind):
    widget = CaptureTimelineRecordBar() if kind == "capture" else TransportBar()
    qtbot.addWidget(widget)
    record = widget.record_pause_btn if kind == "capture" else widget.record_button
    stop = widget.stop_btn if kind == "capture" else widget.record_stop_button
    widget.set_recording_state("starting")
    assert not record.isEnabled()
    assert stop.isEnabled()
    with qtbot.waitSignal(widget.stop_clicked):
        qtbot.mouseClick(stop, Qt.MouseButton.LeftButton)
    widget.set_recording_state("stopped")
    assert record.isEnabled() and not stop.isEnabled()
