from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt

from screen_selector.cv.timeline.bridges.playback_bridge import PlaybackBridge
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    widget = CVAdvancedTimelineWidget()
    qtbot.addWidget(widget)
    widget.set_frame_count(12)
    widget.set_current_frame(2)
    widget.resize(640, 200)
    widget.show()
    qtbot.waitExposed(widget)
    seeks, changes, backend_seeks = [], [], []
    bridge = PlaybackBridge(SimpleNamespace(go_to_frame=backend_seeks.append), widget)
    widget.go_to_frame_requested.connect(bridge.request_go_to_frame)
    widget.go_to_frame_requested.connect(seeks.append)
    widget.timeline_changed.connect(changes.append)
    yield SimpleNamespace(
        widget=widget, seeks=seeks, changes=changes, backend_seeks=backend_seeks
    )
    widget.cleanup()


def _click_frame(qtbot, widget, frame):
    canvas = widget.timeline_canvas
    rect = canvas._timeline_rect()
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round(canvas._x_from_frame(frame)), round(rect.center().y())),
    )


@pytest.mark.parametrize("blocker", ["can_scrub", "starting", "recording"])
def test_click_cannot_seek_backend_while_navigation_blocked(timeline, qtbot, blocker):
    widget = timeline.widget
    activations = []
    widget.frame_activated.connect(activations.append)
    if blocker == "can_scrub":
        widget._state.can_scrub = False
        widget._refresh_ui()
    else:
        widget.set_recording_state(blocker)

    _click_frame(qtbot, widget, 7)

    assert widget._state.current_frame == 2
    assert timeline.seeks == []
    assert timeline.changes == []
    assert timeline.backend_seeks == []
    assert activations == []
    assert widget.timeline_canvas.isEnabled()

    widget.set_recording_state("stopped")
    widget._state.can_scrub = True
    widget._refresh_ui()
    _click_frame(qtbot, widget, 7)

    assert widget._state.current_frame == 7
    assert timeline.seeks == [7]
    assert timeline.changes == [7]
    assert timeline.backend_seeks == [7]
    assert activations == [7]


def test_live_preview_does_not_activate_the_frame_until_clicked(timeline, qtbot):
    widget = timeline.widget
    widget.set_live_hover_preview(True)
    activations = []
    widget.frame_activated.connect(activations.append)
    widget.timeline_canvas.hovered_frame_changed.emit(7)
    assert timeline.seeks == [7] and not activations
    _click_frame(qtbot, widget, 7)
    assert activations == [7]


def test_empty_timeline_click_does_not_request_nonexistent_frame(timeline, qtbot):
    widget = timeline.widget
    widget.set_frame_count(0)

    _click_frame(qtbot, widget, 0)

    assert widget._state.current_frame == 0
    assert timeline.seeks == []
    assert timeline.changes == []
    assert timeline.backend_seeks == []

    widget.set_frame_count(12)
    _click_frame(qtbot, widget, 7)

    assert timeline.seeks == [7]
    assert timeline.changes == [7]
    assert timeline.backend_seeks == [7]
