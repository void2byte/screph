import pytest

from PySide6.QtCore import QPointF, Qt, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.selection.models import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas


_APP = QApplication.instance() or QApplication([])


def _mouse_event(event_type, x: float, y: float, modifiers=Qt.KeyboardModifier.NoModifier):
    point = QPointF(x, y)
    return QMouseEvent(
        event_type,
        point,
        point,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        modifiers,
    )


def _right_mouse_event(event_type, x: float, y: float):
    point = QPointF(x, y)
    return QMouseEvent(
        event_type,
        point,
        point,
        Qt.MouseButton.RightButton,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
    )


def test_canvas_drag_uses_create_selection_mode_without_shift():
    canvas = TimelineCanvas()
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)

    started: list[tuple[int, bool]] = []
    previewed: list[tuple[int, int, bool]] = []
    finished: list[tuple[int, int, bool]] = []
    scrubbed: list[int] = []

    canvas.interval_selection_started.connect(lambda a, add: started.append((a, add)))
    canvas.interval_selection_preview_changed.connect(
        lambda a, c, add: previewed.append((a, c, add))
    )
    canvas.interval_selection_finished.connect(
        lambda a, c, add: finished.append((a, c, add))
    )
    canvas.go_to_frame_requested.connect(scrubbed.append)

    canvas.mousePressEvent(
        _mouse_event(
            QEvent.Type.MouseButtonPress,
            40,
            28,
        )
    )
    canvas.mouseMoveEvent(
        _mouse_event(
            QEvent.Type.MouseMove,
            200,
            28,
        )
    )
    canvas.mouseReleaseEvent(
        _mouse_event(
            QEvent.Type.MouseButtonRelease,
            200,
            28,
        )
    )

    assert canvas.interaction_mode == TimelineCanvas.INTERACTION_IDLE
    assert started
    assert previewed
    assert finished
    assert scrubbed == []


def test_canvas_ctrl_drag_marks_selection_additive():
    canvas = TimelineCanvas()
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)

    started: list[tuple[int, bool]] = []
    canvas.interval_selection_started.connect(lambda a, add: started.append((a, add)))

    canvas.mousePressEvent(
        _mouse_event(
            QEvent.Type.MouseButtonPress,
            40,
            28,
            Qt.KeyboardModifier.ControlModifier,
        )
    )
    canvas.mouseMoveEvent(
        _mouse_event(
            QEvent.Type.MouseMove,
            200,
            28,
            Qt.KeyboardModifier.ControlModifier,
        )
    )

    assert started
    assert started[0][1] is True


def test_canvas_click_preserves_selection_and_goes_to_frame():
    canvas = TimelineCanvas()
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)

    cleared: list[bool] = []
    frames: list[int] = []
    canvas.interval_selection_cleared.connect(lambda: cleared.append(True))
    canvas.go_to_frame_requested.connect(frames.append)

    canvas.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, 40, 28))
    canvas.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, 40, 28))

    assert cleared == []
    assert frames


def test_canvas_ignores_canvas_mouse_flow_during_active_edit_mode():
    canvas = TimelineCanvas()
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)
    canvas.set_interaction_mode(TimelineCanvas.INTERACTION_EDIT_ACTIVE_SELECTION)

    started: list[tuple[int, bool]] = []
    scrubbed: list[int] = []

    canvas.interval_selection_started.connect(lambda a, add: started.append((a, add)))
    canvas.go_to_frame_requested.connect(scrubbed.append)

    canvas.mousePressEvent(
        _mouse_event(
            QEvent.Type.MouseButtonPress,
            100,
            28,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    canvas.mouseMoveEvent(
        _mouse_event(
            QEvent.Type.MouseMove,
            160,
            28,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    canvas.mouseReleaseEvent(
        _mouse_event(
            QEvent.Type.MouseButtonRelease,
            160,
            28,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )

    assert canvas.interaction_mode == TimelineCanvas.INTERACTION_EDIT_ACTIVE_SELECTION
    assert started == []
    assert scrubbed == []


def test_canvas_right_click_on_committed_selection_requests_context_menu():
    canvas = TimelineCanvas()
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)
    selection = TimelineIntervalSelection(
        interval=TimelineInterval(2, 8),
        is_draft=False,
        selection_id="sel_001",
    )
    canvas.set_interval_selection(
        TimelineSelectionSnapshot(selections=(selection,), active=selection)
    )
    requests: list[tuple[object, object]] = []
    canvas.interval_selection_context_menu_requested.connect(
        lambda payload, position: requests.append((payload, position))
    )

    canvas.mousePressEvent(_right_mouse_event(QEvent.Type.MouseButtonPress, 28, 28))

    assert len(requests) == 1
    payload = requests[0][0]
    assert payload["selection_id"] == "sel_001"
    assert payload["start_frame"] == 2
    assert payload["end_frame"] == 8


def test_single_visible_frame_click_never_seeks_outside_viewport(qtbot):
    canvas = TimelineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(50, 50)
    requested = []
    canvas.go_to_frame_requested.connect(requested.append)

    for x in (12, 160, 307):
        canvas.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, x, 28))
        canvas.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, x, 28))

    assert requested == [50, 50, 50]


@pytest.mark.parametrize("interval,x", [(TimelineInterval(2, 8), 14), (TimelineInterval(80, 90), 310)])
def test_offscreen_selection_does_not_open_context_menu(qtbot, interval, x):
    canvas = TimelineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(320, 56)
    canvas.set_frame_count(100)
    canvas.set_visible_range(40, 60)
    selection = TimelineIntervalSelection(interval=interval, selection_id="offscreen")
    canvas.set_interval_selection(TimelineSelectionSnapshot(selections=(selection,), active=selection))
    requests = []
    canvas.interval_selection_context_menu_requested.connect(lambda *args: requests.append(args))

    canvas.mousePressEvent(_right_mouse_event(QEvent.Type.MouseButtonPress, x, 28))

    assert requests == []
    assert canvas._selection_rect(interval.start_frame, interval.end_frame).isEmpty()
