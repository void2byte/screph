"""Shared visual effects preserve real input, live geometry and travel budgets."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QGraphicsScene, QGraphicsSceneMouseEvent, QGraphicsView, QLineEdit, QPushButton, QWidget
from shiboken6 import delete

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor
from screen_selector.cv.practice.presentation import TargetHighlight
from ui_common.action_presentation import ActionPresentation, ActionPresentationStep
from ui_common.demo_timing import DemoTiming
from ui_common.highlight_overlay import HighlightOverlay, visible_widget_global_rect
from ui_common.presentation_input import present_key_press, present_mouse_press, release_presented_input


def surface(qtbot):
    host = QWidget()
    host.resize(540, 300)
    qtbot.addWidget(host)
    first = QPushButton("First", host)
    first.setGeometry(40, 70, 100, 40)
    second = QPushButton("Second", host)
    second.setGeometry(300, 160, 90, 32)
    editor = QLineEdit(host)
    editor.setGeometry(30, 10, 170, 30)
    host.show()
    qtbot.waitExposed(host)
    return host, first, second, editor


@pytest.mark.parametrize("background", ["#ffffff", "#102736", "#298cff"])
@pytest.mark.parametrize("size", [(100, 40), (11, 11)])
def test_yellow_edges_remain_visible_on_light_dark_and_blue_surfaces(qtbot, background, size):
    host, first, _second, _editor = surface(qtbot)
    first.hide()
    palette = host.palette()
    palette.setColor(host.backgroundRole(), QColor(background))
    host.setPalette(palette)
    host.setAutoFillBackground(True)
    rectangle = QRect(220, 70, *size)
    baseline = host.grab().toImage()
    overlay = HighlightOverlay(host)
    overlay.reduced_motion = True
    overlay.set_highlights(rectangle.translated(host.mapToGlobal(QPoint())))
    pixels = host.grab().toImage()
    ratio = pixels.devicePixelRatio()
    content = QRect(round(rectangle.x() * ratio), round(rectangle.y() * ratio),
                    round(rectangle.width() * ratio), round(rectangle.height() * ratio))
    assert pixels.copy(content) == baseline.copy(content)
    outside = rectangle.adjusted(-9, -9, 9, 9).intersected(host.rect())
    yellow = sum(
        pixels.pixelColor(x, y).red() > 190 and pixels.pixelColor(x, y).green() > 155
        and pixels.pixelColor(x, y).blue() < 150
        for x in range(round(outside.left() * ratio), round((outside.right() + 1) * ratio))
        for y in range(round(outside.top() * ratio), round((outside.bottom() + 1) * ratio))
    )
    assert yellow >= 3
    assert not overlay._animation_timer.isActive()


def test_external_frame_does_not_cover_field_text_or_its_native_border(qtbot):
    host, _first, _second, editor = surface(qtbot)
    editor.setGeometry(210, 100, 180, 32)
    editor.setText("12.3456789")
    editor.clearFocus()
    before = host.grab().toImage()
    overlay = HighlightOverlay(host)
    overlay.set_highlights(visible_widget_global_rect(editor, host), animate=False)
    after = host.grab().toImage()
    ratio = after.devicePixelRatio()
    content = QRect(round(editor.x() * ratio), round(editor.y() * ratio),
                    round(editor.width() * ratio), round(editor.height() * ratio))
    assert after.copy(content) == before.copy(content)
    assert after != before  # A visible outline actually surrounds the unchanged field.


@pytest.mark.parametrize("edge, rectangle", [
    ("left", QRect(0, 90, 140, 32)), ("right", QRect(400, 90, 140, 32)),
    ("top", QRect(210, 0, 140, 32)), ("bottom", QRect(210, 268, 140, 32)),
])
def test_frame_uses_only_the_obstructed_visible_edge_and_keeps_field_interior(qtbot, edge, rectangle):
    host, first, _second, editor = surface(qtbot)
    first.hide()
    editor.setGeometry(rectangle)
    editor.setText("12.3456789")
    editor.clearFocus()
    before = host.grab().toImage()
    overlay = HighlightOverlay(host)
    overlay.set_highlights(visible_widget_global_rect(editor, host), animate=False)
    after = host.grab().toImage()
    ratio = after.devicePixelRatio()
    # The exceptional inward stroke belongs to the screen/window edge only.
    inside = rectangle.adjusted(9 if edge == "left" else 0, 9 if edge == "top" else 0,
                                -9 if edge == "right" else 0, -9 if edge == "bottom" else 0)
    interior = QRect(round(inside.x() * ratio), round(inside.y() * ratio),
                     round(inside.width() * ratio), round(inside.height() * ratio))
    assert after.copy(interior) == before.copy(interior)
    assert after != before


def test_display_edge_inside_the_window_also_bounds_the_external_frame(qtbot, monkeypatch):
    host, _first, _second, editor = surface(qtbot)
    editor.setGeometry(210, 100, 180, 32)
    editor.setText("12.3456789")
    editor.clearFocus()
    before = host.grab().toImage()
    display = QRect(host.mapToGlobal(QPoint(212, 0)), host.size())
    monkeypatch.setattr("ui_common.highlight_overlay.QGuiApplication",
                        SimpleNamespace(screens=lambda: [SimpleNamespace(geometry=lambda: display)]))
    overlay = HighlightOverlay(host)
    overlay.set_highlights(visible_widget_global_rect(editor, host), animate=False)
    after = host.grab().toImage()
    ratio = after.devicePixelRatio()
    # The screen starts at x=212 although the window starts at x=0.
    assert overlay._effect_region().contains(QPoint(212, 116))
    interior = QRect(round(222 * ratio), round(editor.y() * ratio),
                     round((editor.geometry().right() + 1 - 222) * ratio), round(editor.height() * ratio))
    assert after.copy(interior) == before.copy(interior)
    assert after != before


def test_frame_crossfade_stays_on_objects_is_bounded_and_freezes_on_pause(qtbot):
    host, first, second, _editor = surface(qtbot)
    now = [0.0]
    overlay = HighlightOverlay(host)
    overlay._now = lambda: now[0]
    origin = visible_widget_global_rect(first, host)
    destination = visible_widget_global_rect(second, host)
    overlay.set_highlights(origin, animate=False)
    initial = overlay.frame_rect
    overlay.set_highlights(destination, transition_seconds=2)
    assert overlay.frame_rect == QRectF(second.geometry())
    assert overlay._target == second.geometry()
    now[0] = .25
    midway = host.grab().toImage()
    assert {frame.toRect().topLeft().x() for frame, _opacity in overlay._visible_frames()} == {first.x(), second.x()}
    # The gap between objects has no travelling box, trail or resize outline.
    assert not overlay._effect_region().contains(QPoint(230, 135))
    overlay.pause_effects()
    now[0] = 60
    assert host.grab().toImage() == midway
    assert not overlay._animation_timer.isActive()
    overlay.resume_effects()
    assert host.grab().toImage() == midway
    overlay.set_highlights(origin)
    assert host.grab().toImage() == midway  # Retargeting preserves the current visible opacity.
    now[0] += .221
    assert overlay.frame_rect == initial
    overlay._animate()
    assert not overlay._animation_timer.isActive()  # A settled frame never pulses.
    overlay.hide()
    assert not overlay._animation_timer.isActive()


def test_live_geometry_updates_snap_and_reduced_motion_disables_transition(qtbot):
    host, first, second, _editor = surface(qtbot)
    overlay = HighlightOverlay(host)
    overlay.set_highlights(visible_widget_global_rect(first, host))
    overlay.set_highlights(visible_widget_global_rect(second, host))
    second.move(290, 120)
    overlay.set_highlights(visible_widget_global_rect(second, host), animate=False)
    assert overlay.frame_rect == QRectF(second.geometry())
    overlay.reduced_motion = True
    overlay.set_highlights(visible_widget_global_rect(first, host))
    assert overlay.frame_rect == QRectF(first.geometry())
    assert not overlay._animation_timer.isActive()


def test_adaptive_short_move_does_not_gain_an_extra_animation_delay(qtbot):
    host, first, second, _editor = surface(qtbot)
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    cursor.point(lambda: first, 1, reduced_motion=False)
    now[0] = .001
    cursor._refresh()
    second.setGeometry(first.geometry().translated(10, 0))
    travel = cursor.point(lambda: second, 1100, reduced_motion=False)
    assert travel == pytest.approx(DemoTiming().pointer_min_move * 1000)
    assert cursor._transition_seconds <= travel / 1000
    now[0] += travel / 1000 + .001
    cursor._refresh()
    assert cursor.resolve is None
    assert cursor.frame_rect == QRectF(cursor.target_rect)
    cursor.stop()


def test_repointing_after_pause_keeps_crossfade_phase_and_remaining_travel(qtbot):
    host, first, second, _editor = surface(qtbot)
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    cursor.point(lambda: first, 1, reduced_motion=True)
    cursor.point(lambda: second, 100, reduced_motion=False, adaptive=False)
    now[0] = .04
    cursor._refresh()
    cursor.pause()
    midway = cursor._visible_frames()
    now[0] = 60
    cursor.resume()
    cursor.point(lambda: second, cursor.duration, reduced_motion=False, adaptive=False)
    resumed = cursor._visible_frames()
    assert [rect for rect, _alpha in resumed] == [rect for rect, _alpha in midway]
    assert [alpha for _rect, alpha in resumed] == pytest.approx([alpha for _rect, alpha in midway])
    now[0] += .061
    cursor._refresh()
    assert cursor.resolve is None
    assert cursor._visible_frames() == ((QRectF(second.geometry()), 1.0),)
    cursor.stop()


def test_scripted_mouse_hold_survives_pulse_expiry_and_legacy_feedback_does_not_duplicate(qtbot):
    host, first, _second, _editor = surface(qtbot)
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    cursor.point(lambda: first, 1, reduced_motion=True)
    clicks = []
    first.clicked.connect(lambda: clicks.append(True))
    cursor.click_pulse()
    QTest.mousePress(first, Qt.MouseButton.LeftButton)
    receipt = present_mouse_press(first, position=first.rect().center())
    assert len(cursor._click_waves) == 1
    assert cursor._feedback_label() == cursor.tr("ЛКМ")
    now[0] = 2
    cursor.freeze()
    assert cursor._feedback_active() and cursor.timer.isActive()
    assert first.isDown() and clicks == []
    QTest.mouseRelease(first, Qt.MouseButton.LeftButton)
    release_presented_input(receipt)
    assert not cursor._held_buttons and clicks == [True]
    cursor._refresh()
    assert not cursor.timer.isActive()
    QTest.mouseClick(first, Qt.MouseButton.LeftButton)
    release_presented_input(present_mouse_press(first, position=first.rect().center()))
    waves = len(cursor._click_waves)
    cursor.click_pulse()
    assert len(cursor._click_waves) == waves
    cursor.stop()


def test_scripted_shortcut_hold_release_and_hidden_cursor_cleanup(qtbot):
    host, _first, _second, editor = surface(qtbot)
    now = [0.0]
    cursor = TourCursor(host, active_clock=ActiveClock(lambda: now[0]))
    cursor.point(lambda: editor, 1, reduced_motion=True)
    QTest.keyPress(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    receipt = present_key_press(editor, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
    now[0] = 3
    assert cursor._feedback_active()
    assert "Ctrl" in cursor._feedback_label() and "A" in cursor._feedback_label()
    QTest.keyRelease(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    release_presented_input(receipt)
    assert not cursor._held_keys
    now[0] += cursor.timing.key_feedback + .01
    cursor._refresh()
    assert not cursor._feedback_active()
    cursor.hide()
    assert not cursor._input_feedback.active
    assert not cursor._animation_timer.isActive()
    QTest.keyPress(editor, Qt.Key.Key_B)
    assert not cursor._held_keys
    QTest.keyRelease(editor, Qt.Key.Key_B)
    cursor.stop()


def test_password_key_label_is_masked_and_foreign_window_input_is_ignored(qtbot):
    host, _first, _second, editor = surface(qtbot)
    foreign = QLineEdit()
    qtbot.addWidget(foreign)
    foreign.show()
    editor.setEchoMode(QLineEdit.EchoMode.Password)
    cursor = TourCursor(host)
    cursor.point(lambda: editor, 1, reduced_motion=True)
    QTest.keyPress(foreign, Qt.Key.Key_X)
    assert not cursor._held_keys
    QTest.keyRelease(foreign, Qt.Key.Key_X)
    QTest.keyPress(editor, Qt.Key.Key_M)
    receipt = present_key_press(editor, Qt.Key.Key_M)
    assert cursor._feedback_label() == cursor.tr("Клавиша")
    QTest.keyRelease(editor, Qt.Key.Key_M)
    release_presented_input(receipt)
    assert cursor._key_text == cursor.tr("Клавиша")
    cursor.stop()


def test_scene_driver_events_use_viewport_coordinates_and_show_modifier_hold(qtbot):
    host, first, _second, _editor = surface(qtbot)
    view = QGraphicsView(host)
    view.setGeometry(210, 20, 280, 230)
    scene = QGraphicsScene(view)
    scene.setSceneRect(0, 0, 120, 100)
    view.setScene(scene)
    view.show()
    cursor = TourCursor(host)
    cursor.point(lambda: first, 1, reduced_motion=True)
    for kind in (QEvent.Type.GraphicsSceneMousePress, QEvent.Type.GraphicsSceneMouseRelease):
        event = QGraphicsSceneMouseEvent(kind)
        event.setScenePos(QPointF(30, 20))
        event.setButton(Qt.MouseButton.LeftButton)
        event.setModifiers(Qt.KeyboardModifier.ShiftModifier)
        QCoreApplication.sendEvent(scene, event)
        if kind == QEvent.Type.GraphicsSceneMousePress:
            receipt = present_mouse_press(scene, position=event.scenePos(), modifiers=event.modifiers())
            expected = view.viewport().mapTo(host, view.mapFromScene(QPointF(30, 20)))
            assert cursor.position == QPointF(expected)
            assert cursor._feedback_label() == "Shift+" + cursor.tr("ЛКМ")
        else:
            release_presented_input(receipt)
    assert not cursor._held_buttons
    cursor.stop()


def test_receipt_steps_keep_frame_for_transition_without_replaying_input(qtbot):
    host, first, second, _editor = surface(qtbot)
    clicks = []
    first.clicked.connect(lambda: clicks.append(True))
    second.clicked.connect(lambda: clicks.append(True))
    presenter = ActionPresentation(host)
    presenter.present([ActionPresentationStep(host, lambda: first, "First"),
                       ActionPresentationStep(host, lambda: second, "Second")])
    cursor = presenter.cursor
    now = [0.0]
    cursor._now = lambda: now[0]
    cursor._transition_start = 0.0
    now[0] = 1.0
    cursor.clock = SimpleNamespace(start=lambda: None, elapsed=lambda: 5000)
    cursor._refresh()
    initial = cursor.frame_rect
    presenter._advance()
    assert presenter.cursor is cursor
    assert cursor._transition_start is not None
    assert cursor._visible_frames() == ((initial, 1.0),)
    assert cursor.target_rect == second.geometry()
    assert not cursor._click_waves and not cursor._held_keys and clicks == []
    presenter.cancel()
    assert not cursor._input_feedback.active


def test_user_input_never_creates_cursor_waves_or_hold_badges(qtbot):
    host, first, _second, editor = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: first, 1, reduced_motion=True)
    point = QPointF(cursor.position)
    QTest.mousePress(first, Qt.MouseButton.LeftButton)
    QTest.keyPress(editor, Qt.Key.Key_X)
    assert first.isDown() and editor.text() == "x"
    assert not cursor._held_buttons and not cursor._held_keys
    assert not cursor._click_waves and cursor._key_at is None
    assert cursor.position == point
    QTest.mouseRelease(first, Qt.MouseButton.LeftButton)
    QTest.keyRelease(editor, Qt.Key.Key_X)
    cursor.stop()


def test_scripted_modifier_release_updates_remaining_mouse_and_key_holds(qtbot):
    host, first, _second, editor = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: first, 1, reduced_motion=True)
    control = present_key_press(editor, Qt.Key.Key_Control)
    key = present_key_press(editor, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
    mouse = present_mouse_press(first, position=first.rect().center(), modifiers=Qt.KeyboardModifier.ControlModifier)
    assert "Ctrl" in cursor._feedback_label()
    release_presented_input(control)
    assert "Ctrl" not in cursor._feedback_label()
    assert "A" in cursor._feedback_label() and cursor.tr("ЛКМ") in cursor._feedback_label()
    release_presented_input(key)
    release_presented_input(mouse)
    cursor.stop()


def test_host_hide_show_resumes_active_move_without_resuming_manual_pause(qtbot):
    host, first, _second, _editor = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: first, 1100, reduced_motion=False)
    host.hide()
    assert not cursor.timer.isActive()
    host.show()
    assert cursor.timer.isActive()
    cursor.pause()
    host.hide()
    host.show()
    assert not cursor.timer.isActive()
    cursor.resume()
    assert cursor.timer.isActive()
    cursor.stop()


@pytest.mark.parametrize("kind", ["key", "mouse"])
def test_scripted_release_survives_deleted_target_and_rejects_previous_cursor_session(qtbot, kind):
    host, first, _second, editor = surface(qtbot)
    cursor = TourCursor(host)
    cursor.point(lambda: first, 1, reduced_motion=True)
    press = (lambda target: present_key_press(target, Qt.Key.Key_A)) if kind == "key" else (
        lambda target: present_mouse_press(target, position=target.rect().center()))
    receipt = press(editor)
    delete(editor)
    release_presented_input(receipt)
    assert not cursor._held_keys and not cursor._held_buttons
    assert not present_key_press(editor, Qt.Key.Key_Return).recipients
    old = press(first)
    cursor.stop(keep_position=True)
    cursor.point(lambda: first, 1, reduced_motion=True)
    current = press(first)
    release_presented_input(old)
    assert cursor._held_keys or cursor._held_buttons
    release_presented_input(current)
    assert not cursor._held_keys and not cursor._held_buttons
    cursor.stop()


def test_cv_practice_uses_shared_frame_tracks_geometry_and_expires_deleted_target(qtbot):
    host, first, second, _editor = surface(qtbot)
    highlight = TargetHighlight(host)
    highlight.show(lambda: first, reduced_motion=True)
    assert isinstance(highlight.band, HighlightOverlay)
    assert highlight.band.frame_rect == QRectF(first.geometry())
    highlight.show(lambda: second, reduced_motion=True)
    assert highlight.band.frame_rect == QRectF(second.geometry())
    second.move(220, 180)
    highlight.refresh()
    assert highlight.band.frame_rect == QRectF(second.geometry())
    delete(second)
    highlight.refresh()
    assert highlight.band is None and not highlight.timer.isActive()


def test_cv_practice_can_enable_motion_again_without_reusing_reduced_motion_state(qtbot):
    host, first, second, _editor = surface(qtbot)
    highlight = TargetHighlight(host)
    highlight.show(lambda: first, reduced_motion=True)
    assert not highlight.band._animation_timer.isActive()
    highlight.show(lambda: second, reduced_motion=False)
    assert highlight.band._animation_timer.isActive()
    highlight.clear()
