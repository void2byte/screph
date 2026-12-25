"""Presentation must show the same target, input and popup as the real action."""
from types import SimpleNamespace
from contextlib import nullcontext

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton, QWidget

from application_test_lab.demo_gestures import click_widget, key_stroke
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor, TourOverlay
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.guided_tour.window_capture import capture_window
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from application_test_lab.journeys.base import LiveJourneyExecution
from ui_common.action_presentation import ActionPresentation, ActionPresentationStep
from ui_common.demo_timing import DemoTiming
from ui_common.presentation_input import present_key_press, present_mouse_press, release_presented_input


def surface(qtbot):
    host = QWidget()
    host.resize(680, 420)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    return host


@pytest.mark.parametrize('original_image', [False, True])
def test_demonstration_restores_magnifier_before_fixture_state(qtbot, tmp_path, original_image):
    host = surface(qtbot)

    class Canvas(QObject):
        source_image_changed = Signal()

    class Manager:
        image_available = original_image
        enabled = original_image
        persisted = []

        def is_magnifier_visible(self):
            return self.enabled

        def toggle_magnifier(self, checked, *, persist=True):
            self.enabled = bool(checked and self.image_available)
            if persist:
                self.persisted.append(checked)

    manager = Manager()
    host.ui_manager = manager
    host.canvas_controller = Canvas(host)
    host.cv_panel_widget = SimpleNamespace(_params_dirty=False)
    mode = {'ai_agent.action_display_mode': 'optimized'}
    host.settings_manager = SimpleNamespace(get_setting=lambda key, default=None: mode.get(key, default),
        set_setting=lambda key, value: mode.update({key: value}) is None)
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: host)
    execution = LiveJourneyExecution(context, scenario_id='demo.program-overview',
        parameters={'reduced_motion': True, 'show_hints': False, 'narration_enabled': False},
        journey=lambda _ex: iter(()))
    execution.start()
    execution.timer.stop()
    # Fixture import activates the saved preference, unlike an empty Canvas.
    manager.image_available = manager.enabled = True
    presentation = DemoPresentation(execution, host)
    assert not manager.enabled
    host.canvas_controller.source_image_changed.emit()
    assert not manager.enabled
    # CanvasScene restores its original source before presentation cleanup.
    manager.image_available = original_image
    execution.cleanup.close()
    assert manager.enabled is original_image
    assert execution.audit.verify() == [{'name': 'demonstration_magnifier',
        'expected': original_image, 'actual': original_image, 'passed': True},
        {'name': 'ai_agent.action_display_mode', 'expected': 'optimized', 'actual': 'optimized', 'passed': True},
        {'name': 'cv_parameter_dirty', 'expected': False, 'actual': False, 'passed': True}]
    assert manager.persisted == []


def probe(host):
    return SimpleNamespace(host=host, timing=DemoTiming(), cancel_requested=False,
                           cursor=SimpleNamespace(click_pulse=lambda: None, key_pulse=lambda _label: None,
                                                  plan_action=lambda *_args, **_options: None, action_forecast=None,
                                                  intent=lambda *_args, **_options: nullcontext()),
                           _settle=lambda seconds: seconds)


def test_held_click_never_activates_a_control_that_moved_away(qtbot):
    host = surface(qtbot)
    button = QPushButton('Moving target', host)
    button.setGeometry(20, 30, 120, 35)
    button.show()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    presenter = probe(host)
    flow = click_widget(presenter, button, move=lambda _widget: iter(()))
    assert next(flow) == presenter.timing.before_click
    assert next(flow) == presenter.timing.click_hold
    assert button.isDown()
    button.move(450, 30)
    assert list(flow) == []
    assert not button.isDown() and clicks == []


def test_click_reveals_target_again_when_layout_moves_during_attention_pause(qtbot):
    from PySide6.QtWidgets import QScrollArea, QVBoxLayout
    from application_test_lab.guided_tour.visibility import clipped_rect
    host = surface(qtbot)
    area = QScrollArea(host)
    area.setWidgetResizable(True)
    area.setGeometry(20, 20, 500, 300)
    content = QWidget()
    layout = QVBoxLayout(content)
    growing = QWidget(content)
    growing.setMinimumHeight(500)
    button = QPushButton("Refresh graph", content)
    layout.addWidget(growing)
    layout.addWidget(button)
    layout.addSpacing(100)
    area.setWidget(content)
    area.show()
    QApplication.processEvents()
    moves, clicks = [], []
    button.clicked.connect(lambda: clicks.append(True))
    def move(_widget):
        area.ensureWidgetVisible(button, 12, 12)
        QApplication.processEvents()
        moves.append(button.mapTo(host, QPoint()))
        yield from ()
    presenter = probe(host)
    flow = click_widget(presenter, button, move=move, feedback=False)
    assert next(flow) == presenter.timing.before_click
    assert not clipped_rect(button, host).isEmpty()
    growing.setMinimumHeight(750)
    QApplication.processEvents()
    QApplication.processEvents()
    assert clipped_rect(button, host).isEmpty()
    # A fresh reveal and cursor movement precede input after the reflow.
    assert next(flow) == presenter.timing.before_click
    assert len(moves) == 2 and not button.isDown()
    assert next(flow) == presenter.timing.click_hold
    assert list(flow) == []
    assert clicks == [True]


def test_click_stops_after_bounded_reveals_of_an_unstable_target(qtbot):
    host = surface(qtbot)
    button = QPushButton("Moving layout", host)
    button.setGeometry(20, 30, 120, 35)
    button.show()
    clicks, moves = [], []
    button.clicked.connect(lambda: clicks.append(True))
    def move(_widget):
        moves.append(True)
        yield from ()
    presenter = probe(host)
    flow = click_widget(presenter, button, move=move, feedback=False)
    for attempt in range(3):
        assert next(flow) == presenter.timing.before_click
        button.move(40+attempt*20, 30)
    with pytest.raises(RuntimeError, match="layout kept moving"):
        next(flow)
    assert len(moves) == 3 and clicks == [] and not button.isDown()


def test_click_cancellation_during_reveal_does_not_press(qtbot):
    host = surface(qtbot)
    button = QPushButton("Cancel after reflow", host)
    button.setGeometry(20, 30, 140, 35)
    button.show()
    presenter = probe(host)
    flow = click_widget(presenter, button, move=lambda _widget: iter(()), feedback=False)
    assert next(flow) == presenter.timing.before_click
    button.move(200, 30)
    assert next(flow) == presenter.timing.before_click
    presenter.cancel_requested = True
    assert list(flow) == [] and not button.isDown()


@pytest.mark.parametrize('state', ['hidden', 'disabled'])
def test_keyboard_never_edits_an_unavailable_target(qtbot, state):
    host = surface(qtbot)
    editor = QLineEdit('unchanged', host)
    editor.show()
    if state == 'hidden':
        editor.hide()
    else:
        editor.setEnabled(False)
    with pytest.raises(RuntimeError, match='hidden or disabled'):
        list(key_stroke(probe(host), editor, Qt.Key.Key_A))
    assert editor.text() == 'unchanged'


@pytest.mark.parametrize('gesture', ['key', 'click'])
def test_scripted_input_respects_a_modal_dialog(qtbot, gesture):
    host = surface(qtbot)
    editor = QLineEdit('unchanged', host)
    editor.show()
    button = QPushButton('Blocked', host)
    button.move(20, 80)
    button.show()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    modal = QDialog(host)
    modal.setModal(True)
    modal_editor = QLineEdit('dialog', modal)
    modal.show()
    qtbot.waitUntil(lambda: QApplication.activeModalWidget() is modal)
    flow = (key_stroke(probe(host), editor, Qt.Key.Key_A) if gesture == 'key' else
            click_widget(probe(host), button, move=lambda _widget: iter(())))
    with pytest.raises(RuntimeError, match='blocked by a modal'):
        list(flow)
    assert editor.text() == 'unchanged' and clicks == []
    modal_editor.selectAll()
    list(key_stroke(probe(modal), modal_editor, Qt.Key.Key_A))
    assert modal_editor.text() == 'a'
    modal.close()


@pytest.mark.parametrize('text', ['old → new', 'Нижний порог: 45 → 71'])
def test_agent_caption_does_not_cover_the_result_and_covered_target_is_skipped(qtbot, text):
    host = surface(qtbot)
    target = QPushButton('Applied result', host)
    target.setGeometry(100, 140, 340, 100)
    target.show()
    presenter = ActionPresentation(host, reduced_motion=True)
    presenter.present([ActionPresentationStep(host, lambda: target, text)])
    assert presenter.active
    assert not presenter.caption.geometry().intersects(target.geometry().adjusted(-6, -6, 6, 6))
    assert presenter.caption.heightForWidth(presenter.caption.width()) == presenter.caption.heightForWidth(600)
    presenter.cancel()
    cover = QWidget(host)
    cover.setGeometry(target.geometry())
    cover.setAutoFillBackground(True)
    cover.show()
    cover.raise_()
    presenter.present([ActionPresentationStep(host, lambda: target, 'hidden result')])
    assert not presenter.active and presenter.caption is None


def test_caption_recovers_after_a_temporary_small_window(qtbot):
    host = surface(qtbot)
    overlay = TourOverlay(host)
    overlay.present({'id': '1', 'title': 'Result', 'on_screen': 'Ready'}, 'Ready')
    host.resize(350, 420)
    QApplication.processEvents()
    assert overlay.property('tourLayoutError')
    host.resize(680, 420)
    QApplication.processEvents()
    assert overlay.property('tourLayoutError') is None
    assert host.rect().contains(overlay.geometry())
    overlay.dispose()


def test_presentation_survives_deletion_of_transient_dialog_host(qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    host = surface(qtbot)
    execution = SimpleNamespace(parameters={"show_hints": False}, defer=lambda *_: None,
                                cancel=lambda: None)
    presentation = DemoPresentation(execution, host)
    dialog = QDialog(host)
    dialog.resize(500, 350)
    dialog.show()
    presentation.set_host(dialog)
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(dialog)
    assert isValid(presentation.overlay) and isValid(presentation.cursor)
    presentation.set_host(host)
    assert presentation.overlay.parentWidget() is host
    assert presentation.cursor.parentWidget() is host
    assert presentation.overlay._host is host
    host.resize(700, 450)
    QApplication.processEvents()
    # An explicitly released dialog must not steal the presentation back from
    # its next host when the old dialog is destroyed later.
    old_dialog, next_dialog = QDialog(host), QDialog(host)
    for window in (old_dialog, next_dialog):
        window.resize(500, 350)
        window.show()
    presentation.set_host(old_dialog)
    presentation.set_host(next_dialog)
    old_dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert presentation.overlay.parentWidget() is next_dialog
    assert presentation.cursor.parentWidget() is next_dialog
    presentation.set_host(host)
    presentation.close()


def test_popup_row_frame_keeps_neighboring_items_readable(qtbot):
    host = surface(qtbot)
    combo = QComboBox(host)
    for row, text in enumerate(('Признак · Пиксель', 'Признак · Область', 'Признак · Шаблон')):
        combo.addItem(text, row)
    combo.setGeometry(100, 100, 250, 30)
    combo.show()
    original_spacing = combo.view().spacing()
    execution = Execution()
    presentation = DemoPresentation(execution, host)
    flow = presentation.choose(combo, 1)
    try:
        for pause in flow:
            qtbot.wait(round(pause * 1000))
            if (presentation.cursor.parentWidget() is combo.view().window()
                    and pause == presentation.timing.before_click):
                break
        else:
            pytest.fail('Choice never reached the visible row')
        view, popup = combo.view(), combo.view().window()
        with presentation.cursor.without_drawing():
            before = popup.grab().toImage()
        after = popup.grab().toImage()
        ratio = after.devicePixelRatio()
        for row in (0, 2):
            index = combo.model().index(row, 0)
            rectangle = view.visualRect(index).translated(view.viewport().mapTo(popup, QPoint()))
            pixels = QRect(round(rectangle.x()*ratio), round(rectangle.y()*ratio),
                           round(rectangle.width()*ratio), round(rectangle.height()*ratio))
            assert before.copy(pixels) == after.copy(pixels)
        assert after != before
    finally:
        execution.cancel_requested = True
        flow.close()
        presentation.close()
    assert combo.view().spacing() == original_spacing


def test_point_finishes_on_geometry_that_changed_after_the_last_travel_tick(qtbot):
    host = surface(qtbot)
    target = QPushButton('Reflowed target', host)
    target.setGeometry(100, 90, 180, 30)
    target.show()
    cursor = TourCursor(host)
    cursor.point(lambda: target, 1, reduced_motion=True)
    old = QPointF(cursor.position)
    target.move(300, 140)
    cursor.finish_point()
    assert cursor.position != old
    assert cursor.position == QPointF(target.geometry().center())
    assert cursor.position == QPointF(cursor.target_rect.center())
    assert cursor.resolve is None and not cursor.timer.isActive()
    cursor.stop()


@pytest.mark.parametrize("native_trace", [False, True])
def test_clean_snapshot_preserves_real_and_presented_held_input(qtbot, tmp_path, native_trace):
    host = surface(qtbot)
    button = QPushButton('Hold', host)
    button.setGeometry(60, 80, 130, 40)
    button.show()
    cursor = TourCursor(host)
    cursor.point(lambda: button, 1, reduced_motion=False)
    cursor.clock = SimpleNamespace(elapsed=lambda: 1000)
    cursor._refresh()
    QTest.mousePress(button, Qt.MouseButton.LeftButton)
    mouse = present_mouse_press(button, position=button.rect().center())
    key = present_key_press(button, Qt.Key.Key_Control)
    generation = cursor._input_feedback.generation
    cursor.pause()
    owner = QObject()
    owner.scenario_id = "demo.guided-tour"
    owner.output, owner.parameters, owner.clock = tmp_path, {"debug_capture_actions": native_trace}, ActiveClock()
    owner.host, owner.cursor, owner.overlay = host, cursor, QWidget(host)
    recording = TourRecording(owner, video=False)
    owner.recording = recording
    recording._trace_step = "GT-052"
    recording._trace_started = owner.clock.elapsed()
    try:
        result = recording.snapshot('held.png')
        assert button.isDown()
        assert cursor._held_buttons and cursor._held_keys
        assert cursor._input_feedback.generation == generation
        assert cursor._paused_at is not None and not cursor.timer.isActive()
        clean = QImage(str(tmp_path / result['clean']['file']))
        annotated = QImage(str(tmp_path / result['annotated']['file']))
        assert not clean.isNull() and clean != annotated
        release_presented_input(mouse)
        release_presented_input(key)
        assert not cursor._held_buttons and not cursor._held_keys
    finally:
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        recording.close()
        cursor.stop()


def test_recording_captures_owned_popup_outside_host_without_other_window(qtbot):
    host = surface(qtbot)
    host.resize(300, 180)
    combo = QComboBox(host)
    combo.setGeometry(220, 120, 75, 30)
    for number in range(8):
        combo.addItem(f'Choice {number}', number)
    combo.view().setStyleSheet('background: #00ffff; color: black;')
    combo.show()
    other = QWidget()
    qtbot.addWidget(other)
    other.setStyleSheet('background: #ff00ff;')
    other.resize(110, 90)
    other.show()
    combo.showPopup()
    QApplication.processEvents()
    capture = capture_window(host)
    assert capture.popups and capture.bounds.contains(
        combo.view().window().geometry())
    assert capture.image.width() == round(capture.bounds.width() * host.devicePixelRatioF())
    colors = [capture.image.pixelColor(x, y).name()
              for y in range(0, capture.image.height(), 3)
              for x in range(0, capture.image.width(), 3)]
    assert '#00ffff' in colors and '#ff00ff' not in colors
    combo.hidePopup()


class Execution:
    parameters = {'reduced_motion': True, 'show_hints': False, 'narration_enabled': False}
    cancel_requested = False

    def defer(self, *_args):
        pass

    def cancel(self):
        self.cancel_requested = True

    def settle(self, seconds):
        return seconds


@pytest.mark.parametrize('cancel', ['none', 'open', 'item'])
@pytest.mark.parametrize('speed,attention', [(100, 100), (200, 50)])
def test_visible_choice_commits_once_or_cancels_without_selection(qtbot, cancel, speed, attention):
    host = surface(qtbot)
    combo = QComboBox(host)
    combo.setGeometry(30, 40, 200, 32)
    for name in ('First account', 'Second account', 'Requested account'):
        combo.addItem(name, 'same-model')
    combo.show()
    activated = []
    combo.activated.connect(activated.append)
    execution = Execution()
    execution.parameters = {**execution.parameters, 'speed_percent': speed, 'action_pause_percent': attention}
    presentation = DemoPresentation(execution, host)
    releases = []

    class ReleaseProbe(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.MouseButtonRelease:
                popup = combo.view().window()
                releases.append((popup.isVisible(), presentation.cursor.parentWidget() is popup))
            return False

    release_probe = ReleaseProbe(combo)
    combo.view().viewport().installEventFilter(release_probe)
    flow = presentation.choose(combo, 'same-model', index=2)
    holds = []
    try:
        for _wait in flow:
            qtbot.wait(round(_wait * 1000))
            if presentation.cursor._held_buttons or presentation.cursor._held_keys:
                holds.append((presentation.cursor.parentWidget(), combo.currentIndex(),
                              "key" if presentation.cursor._held_keys else "mouse"))
                if len(holds) == {'none': 0, 'open': 1, 'item': 2}[cancel]:
                    execution.cancel_requested = True
                    flow.close()
                    break
        assert len(holds) == (1 if cancel == 'open' else 2)
        assert holds[0][0] is host
        assert holds[0][2] == "key"
        if len(holds) == 2:
            assert holds[1][0] is combo.view().window()
            assert holds[1][2] == "mouse"
        assert combo.currentIndex() == (2 if cancel == 'none' else 0)
        assert activated == ([2] if cancel == 'none' else [])
        assert releases == ([] if cancel == 'open' else [(True, True)])
        assert not combo.view().isVisible()
        assert presentation.cursor.parentWidget() is host
        assert not presentation.cursor._held_buttons
        assert not presentation.cursor._held_keys
    finally:
        flow.close()
        presentation.close()


def test_window_transfer_preserves_pointer_global_position_and_pause(qtbot):
    host = surface(qtbot)
    other = surface(qtbot)
    other.move(host.x() + 120, host.y() + 50)
    cursor = TourCursor(host)
    button = QPushButton('Target', host)
    button.setGeometry(140, 120, 100, 35)
    button.show()
    cursor.point(lambda: button, 1, reduced_motion=True)
    origin = cursor.mapToGlobal(cursor.position.toPoint())
    cursor.pause()
    cursor.set_host(other)
    assert cursor.mapToGlobal(cursor.position.toPoint()) == origin
    assert cursor._has_position and cursor._paused_at is not None
    assert not cursor.timer.isActive()
    cursor.stop()
