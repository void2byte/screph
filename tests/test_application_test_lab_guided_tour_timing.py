"""Observable intervals, gradual Unicode input and safe cancellation of a click."""
from types import SimpleNamespace
from contextlib import nullcontext

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor
from application_test_lab.guided_tour.steps_canvas import CanvasSteps
from ui_common.demo_timing import DemoTiming
from application_test_lab.guided_tour.visibility import reveal_target, target_widget


class GestureProbe(CanvasSteps):
    timing = DemoTiming()
    cancel_requested = False
    cursor = SimpleNamespace(click_pulse=lambda: None, key_pulse=lambda _label: None,
                             plan_action=lambda *_args, **_options: None, action_forecast=None,
                             intent=lambda *_args, **_options: nullcontext())

    def _point(self, _widget):
        self.host = target_widget(_widget).window()
        yield self.timing.pointer_move

    def _settle(self, seconds):
        return seconds


def test_cursor_caption_reading_budget_grows_and_slow_adds_time():
    timing = DemoTiming()
    short = timing.reading_seconds('Область выбрана.')
    long = timing.reading_seconds(' '.join(['изображение'] * 100))
    assert timing.reading_seconds('') == 0
    assert long > short
    assert long >= 100/3
    assert DemoTiming.for_pace('slow').reading_seconds('Подсказка') == pytest.approx(
        timing.reading_seconds('Подсказка') * 1.5)
    assert timing.reading_seconds('x' * 600) >= 40


def test_attention_scale_changes_input_holds_but_not_motion_or_distance():
    normal = DemoTiming.for_pace('natural')
    deliberate = DemoTiming.for_pace('natural', action_pause_percent=150)
    assert deliberate.before_click == pytest.approx(normal.before_click * 1.5)
    assert deliberate.click_hold == pytest.approx(normal.click_hold * 1.5)
    assert deliberate.key_feedback == pytest.approx(normal.key_feedback * 1.5)
    assert deliberate.pointer_move == normal.pointer_move
    assert deliberate.pointer_min_move == normal.pointer_min_move
    assert deliberate.pointer_reference_distance == normal.pointer_reference_distance == 770
    fast = DemoTiming.for_pace('natural', speed_percent=200)
    assert fast.pointer_move == pytest.approx(normal.pointer_move / 2)
    assert fast.pointer_reference_distance == normal.pointer_reference_distance


def test_local_timing_override_requires_an_explicit_reason():
    with pytest.raises(ValueError):
        DemoTiming().with_overrides(reason='', region_reveal=2)
    timing = DemoTiming().with_overrides(reason='The source region needs more time', region_reveal=2)
    assert timing.region_reveal == 2
    assert timing.override_reason == 'The source region needs more time'


@pytest.mark.parametrize(('show_hints', 'narration_enabled', 'reading_hold'), [
    (False, False, False), (False, True, False), (True, True, False), (True, False, True),
])
def test_reading_holds_exist_only_for_visible_text_without_voice(show_hints, narration_enabled, reading_hold):
    timing = DemoTiming().for_description_mode(show_hints=show_hints, narration_enabled=narration_enabled)
    assert (timing.chapter_lead > 0) is reading_hold
    assert (timing.result_hold > 0) is reading_hold
    assert timing.feedback == DemoTiming().feedback


def test_incremental_unicode_edit_replaces_selection(qtbot):
    editor = QLineEdit('old value')
    qtbot.addWidget(editor)
    editor.show()
    flow = GestureProbe()._type_widget(editor, 'Набор')
    assert next(flow) == 1.1
    assert next(flow) == .45
    assert next(flow) == .22
    for text in ('Н', 'На', 'Наб', 'Набо', 'Набор'):
        assert next(flow) == .025
        assert editor.text() == text
    assert next(flow) == .45
    with pytest.raises(StopIteration):
        next(flow)


@pytest.mark.parametrize('cancel', [False, True])
def test_button_stays_pressed_before_release_and_cancel_never_clicks(qtbot, cancel):
    button = QPushButton('Commit')
    qtbot.addWidget(button)
    button.show()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    probe = GestureProbe()
    flow = probe._click_widget(button)
    next(flow)  # cursor movement
    next(flow)  # deliberate pause before press
    assert next(flow) == .22
    assert button.isDown() and not clicks
    if cancel:
        probe.cancel_requested = True
        flow.close()
        assert not clicks
    else:
        assert next(flow) == .45
        assert clicks == [True]
        flow.close()
    assert not button.isDown()


def test_positioned_modifier_click_uses_real_local_point_and_shows_key_badge(qtbot):
    class ObservedButton(QPushButton):
        press = None

        def mousePressEvent(self, event):
            self.press = (event.position().toPoint(), event.modifiers())
            super().mousePressEvent(event)

    button = ObservedButton('Target')
    button.resize(120, 40)
    qtbot.addWidget(button)
    button.show()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    badges = []
    probe = GestureProbe()
    probe.cursor = SimpleNamespace(click_pulse=lambda: None, key_pulse=badges.append,
                                   plan_action=lambda *_args, **_options: None, action_forecast=None,
                                   intent=lambda *_args, **_options: nullcontext())
    flow = probe._click_widget(
        button, position=lambda: QPoint(8, 8),
        modifiers=Qt.KeyboardModifier.ControlModifier)
    assert list(flow) == [probe.timing.pointer_move, probe.timing.before_click,
                          probe.timing.click_hold, probe.timing.feedback]
    assert button.press == (QPoint(8, 8), Qt.KeyboardModifier.ControlModifier)
    assert badges == ['Ctrl']
    assert clicks == [True]


def test_canvas_steps_cursor_points_at_positioned_click_and_cancel_releases(qtbot):
    host = QWidget()
    host.resize(500, 300)
    qtbot.addWidget(host)
    button = QPushButton('Target', host)
    button.setGeometry(260, 140, 120, 40)
    host.show()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))

    class PositionedProbe(CanvasSteps):
        timing = DemoTiming()
        parameters = {'reduced_motion': True}
        panel_focus = None
        cancel_requested = False

        def _settle(self, seconds):
            return seconds

    probe = PositionedProbe()
    probe.host = host
    probe.overlay = SimpleNamespace(avoid=lambda _rectangle: None)
    probe.cursor = TourCursor(host, timing=probe.timing)
    local = QPoint(8, 8)
    try:
        flow = probe._click_widget(button, position=lambda: local)
        next(flow)
        expected = button.mapTo(host, local)
        assert probe.cursor.position.x() == expected.x()
        assert probe.cursor.position.y() == expected.y()
        next(flow)
        assert next(flow) == probe.timing.click_hold
        assert button.isDown()
        assert probe.cursor._feedback_label() == probe.cursor.tr("ЛКМ")
        probe.cancel_requested = True
        flow.close()
        assert not button.isDown()
        assert not probe.cursor._held_buttons
        assert clicks == []
    finally:
        probe.cursor.stop()


class _KeyObserver(QObject):
    def __init__(self):
        super().__init__()
        self.events = []

    def eventFilter(self, _obj, event):
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            self.events.append((event.type(), event.key()))
        return False


def test_key_gesture_holds_real_key_until_resumed_and_releases_on_close(qtbot):
    editor = QLineEdit()
    qtbot.addWidget(editor)
    editor.show()
    observer = _KeyObserver()
    editor.installEventFilter(observer)
    probe = GestureProbe()
    labels = []
    probe.cursor = SimpleNamespace(key_pulse=labels.append, plan_action=lambda *_args, **_options: None,
                                   action_forecast=None)
    flow = probe._press_key(editor, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
    assert next(flow) == probe.timing.key_hold
    assert labels and 'A' in labels[0]
    assert (QEvent.Type.KeyPress, Qt.Key.Key_A) in observer.events
    assert (QEvent.Type.KeyRelease, Qt.Key.Key_A) not in observer.events
    probe.cancel_requested = True
    flow.close()
    assert (QEvent.Type.KeyRelease, Qt.Key.Key_A) in observer.events


def test_cursor_duration_and_pause_keep_the_same_position(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 600)
    button = QPushButton('Target', host)
    button.setGeometry(700, 300, 100, 40)
    host.show()
    now = [0.0]
    clock = ActiveClock(lambda: now[0])
    cursor = TourCursor(host, active_clock=clock)
    cursor.point(lambda: button, 1100, reduced_motion=False)
    cursor.timer.stop()
    now[0] = .55
    cursor._refresh()
    halfway = cursor.position.x()
    assert 350 < halfway < 400
    clock.pause()
    now[0] = 30
    cursor._refresh()
    assert cursor.position.x() == halfway
    clock.resume()
    now[0] += .55
    cursor._refresh()
    assert cursor.position.x() == pytest.approx(cursor.target_rect.center().x())
    cursor.stop()


def test_completed_cursor_move_stays_put_when_previous_control_scrolls(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 600)
    button = QPushButton('Target', host)
    button.setGeometry(700, 300, 100, 40)
    host.show()
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    cursor.point(lambda: button, 1100, reduced_motion=False)
    now[0] = 1.1
    cursor._refresh()
    arrived = cursor.position
    assert cursor.resolve is None
    button.move(100, 200)
    cursor._refresh()
    assert cursor.position == arrived
    cursor.stop()


def test_already_visible_nearby_control_adds_no_reveal_pause(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(600, 400)
    button = QPushButton('Next', host)
    button.setGeometry(80, 80, 100, 40)
    host.show()
    tour = SimpleNamespace(host=host, panel_focus=None,
                           overlay=SimpleNamespace(avoid=lambda _rect: None),
                           timing=DemoTiming(), _settle=lambda seconds: seconds)
    assert list(reveal_target(tour, button)) == []


def test_pointer_travel_is_shorter_between_nearby_controls(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 600)
    first = QPushButton('First', host)
    first.setGeometry(700, 300, 80, 40)
    second = QPushButton('Second', host)
    second.setGeometry(800, 300, 80, 40)
    host.show()
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    first_ms = cursor.point(lambda: first, 1100, reduced_motion=False)
    now[0] = 1.1
    cursor._refresh()
    second_ms = cursor.point(lambda: second, 1100, reduced_motion=False)
    assert first_ms > 900
    assert second_ms < 300
    cursor.stop()
