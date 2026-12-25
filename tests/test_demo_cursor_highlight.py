"""Live target geometry must survive scroll, resize and a stationary pointer."""
from types import SimpleNamespace
from contextlib import nullcontext

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QPushButton, QScrollArea, QWidget
from shiboken6 import delete

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor
from application_test_lab.guided_tour.steps_canvas import CanvasSteps
from application_test_lab.guided_tour.visibility import VisibleTarget
from ui_common.highlight_overlay import HighlightOverlay
from ui_common.presentation_cursor import DemoCursor


def surface(qtbot):
    host = QWidget()
    host.resize(520, 360)
    qtbot.addWidget(host)
    scroll = QScrollArea(host)
    scroll.setGeometry(40, 30, 300, 220)
    content = QWidget()
    content.resize(600, 900)
    button = QPushButton("Target", content)
    button.setGeometry(60, 100, 100, 40)
    scroll.setWidget(content)
    host.show()
    qtbot.waitExposed(host)
    return host, scroll, button


def test_frame_follows_scroll_without_dragging_pointer(qtbot):
    host, scroll, button = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: button, 1, reduced_motion=True)
    original = QPointF(cursor.position)
    initial_frame = cursor.target_rect
    assert isinstance(cursor, HighlightOverlay)
    assert cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert not cursor.timer.isActive()
    scroll.verticalScrollBar().setValue(50)
    qtbot.waitUntil(lambda: cursor.target_rect == initial_frame.translated(0, -50))
    assert cursor.position == original
    scroll.verticalScrollBar().setValue(300)
    qtbot.waitUntil(lambda: cursor.target_rect is None)
    assert cursor._target.isEmpty()
    scroll.verticalScrollBar().setValue(0)
    qtbot.waitUntil(lambda: cursor.target_rect == initial_frame)
    cursor.stop()
    assert not cursor._highlight_timer.isActive()


def test_visible_projection_matches_widget_and_clips_after_resize(qtbot):
    host, scroll, button = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: button, 1, reduced_motion=True)
    expected = cursor.target_rect
    cursor.point(lambda: VisibleTarget(button, host), 1, reduced_motion=True)
    assert cursor.target_rect == expected
    scroll.setGeometry(90, 50, 300, 220)
    qtbot.waitUntil(lambda: cursor.target_rect == expected.translated(50, 20))
    host.resize(180, 130)
    qtbot.waitUntil(lambda: cursor.target_rect is None)


def test_destroyed_target_removes_frame_and_tracker(qtbot):
    host, _scroll, button = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: button, 1, reduced_motion=True)
    delete(button)
    qtbot.waitUntil(lambda: cursor.target_rect is None)
    assert not cursor._highlight_timer.isActive()
    assert cursor._target.isEmpty()


def test_pulse_stays_at_click_and_uses_paused_presentation_clock(qtbot):
    host, _scroll, button = surface(qtbot)
    now = [0.0]
    clock = ActiveClock(lambda: now[0])
    cursor = TourCursor(host, active_clock=clock)
    cursor.point(lambda: button, 1, reduced_motion=True)
    clicked = QPointF(cursor.position)
    cursor.click_pulse()
    cursor.key_pulse("Ctrl+Z")
    clock.pause()
    now[0] = 30
    button.move(button.pos() + QPoint(20, 0))
    cursor.point(lambda: button, 1, reduced_motion=True)
    assert cursor._pulse_position == clicked
    assert cursor.position != clicked
    assert cursor._feedback_active()
    clock.resume()
    now[0] += 1
    cursor._refresh()
    assert not cursor._feedback_active()
    assert not cursor.timer.isActive()


def test_native_cursor_pause_preserves_feedback_and_live_target(qtbot):
    host, _scroll, button = surface(qtbot)
    now = [0.0]
    cursor = DemoCursor(host)
    cursor._now = lambda: now[0]
    cursor.point(lambda: button, 1, reduced_motion=True)
    cursor.click_pulse()
    cursor.pause()
    assert cursor.isVisible()
    assert not cursor.timer.isActive() and not cursor._highlight_timer.isActive()
    now[0] = 60
    cursor.resume()
    assert cursor._feedback_active()
    assert cursor.timer.isActive() and cursor._highlight_timer.isActive()
    now[0] += cursor.timing.click_pulse + .1
    cursor._refresh()
    assert not cursor.timer.isActive()
    assert cursor._highlight_timer.isActive()
    cursor.stop()


def test_already_deleted_projection_does_not_restart_tracking(qtbot):
    host, _scroll, button = surface(qtbot)
    target = VisibleTarget(button, host)
    delete(button)
    cursor = TourCursor(host)
    cursor.point(lambda: target, 1, reduced_motion=True)
    assert not cursor.timer.isActive()
    assert not cursor._highlight_timer.isActive()
    assert not cursor.isVisible()


def test_canvas_drag_highlight_resolves_after_mouse_release():
    class DragSteps(CanvasSteps):
        def _point_canvas(self, *_coordinates):
            yield None

        def _settle(self, _seconds):
            return None

        def _wait(self, predicate, *_args):
            assert predicate()
            return None

    class TracingCursor:
        tracing = False
        trace_error = ""

        def intent(self, *_args, **_options):
            return nullcontext()

        def click_pulse(self):
            pass

        def trace(self, resolve, _milliseconds, *, on_progress, reduced_motion):
            assert reduced_motion is False
            self.highlight_target = resolve
            on_progress(1.0)

    released = []
    scene = SimpleNamespace(
        press=lambda *_point: None,
        move=lambda *_point, held: None,
        release=lambda *point: released.append(point),
    )
    steps = DragSteps()
    steps.scene = scene
    steps.cursor = TracingCursor()
    steps.timing = SimpleNamespace(before_click=0, drag=0.01, feedback=0)
    steps.parameters = {"reduced_motion": False}

    list(steps._drag((10, 20), (110, 80)))

    assert released == [(110, 80)]
    assert steps.held_point is None
    assert not steps.gesture_active
    # TourCursor keeps this resolver for subsequent highlight timer ticks.
    midpoint = steps.cursor.highlight_target(0.5)
    destination = steps.cursor.highlight_target(1.0)
    assert (midpoint.x, midpoint.y) == (60, 50)
    assert (destination.x, destination.y) == (110, 80)
