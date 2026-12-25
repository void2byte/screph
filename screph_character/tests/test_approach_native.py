"""Separate native backing-store and original-widget input qualification."""

import json
import math
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QPalette
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

from screph_character.presentation.targets import WidgetTarget
from screph_character.robot_actor import RobotActor


pytestmark = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() in {"offscreen", "minimal"},
    reason="Native window buffers and desktop hit testing require a visible desktop",
)
ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts" / "approach-verification" / "native"


def native_surface(qtbot, source_type):
    window = QWidget()
    window.setWindowTitle("Screph approach native qualification")
    window.resize(1260, 760)
    qtbot.addWidget(window)
    palette = window.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#182630"))
    window.setPalette(palette)
    window.setAutoFillBackground(True)
    source = source_type("Original live widget", window)
    source.setObjectName("nativeApproachSource")
    source.setGeometry(610, 220, 190, 44)
    if isinstance(source, QPushButton):
        source.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    avoid = QWidget(window)
    avoid.setObjectName("nativeProtectedWidget")
    avoid.setGeometry(980, 50, 120, 80)
    avoid.setAutoFillBackground(True)
    window.show()
    window.raise_()
    window.activateWindow()
    qtbot.waitExposed(window)
    qtbot.waitUntil(window.isActiveWindow)
    QCursor.setPos(window.mapToGlobal(QPoint(-30, -30)))
    qtbot.wait(100)  # Allow the native compositor to settle before its baseline.
    return window, source, avoid


def capture(window, stem, phase):
    image = window.screen().grabWindow(int(window.winId())).toImage()
    assert not image.isNull(), "Native window capture is unavailable"
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    assert image.save(str(ARTIFACTS / f"{stem}-{phase}.png"))
    return image


def run_to_ready(qtbot, actor):
    phases = set()
    for _ in range(1800):
        actor.advance_frame(.02)
        phases.add(actor.motion_frame.flight_phase)
        qtbot.wait(1)  # Deliver each moving pose to the real backing store.
        if actor.approach_state.point_ready:
            return sorted(phases - {""})
        assert actor.approach_state.outcome is None, actor.approach_state
    pytest.fail(f"Native approach did not reach pointing readiness: {actor.approach_state}")


def widget_scene_rect(actor, widget):
    binding = WidgetTarget(widget, actor, capture_required=False)
    try:
        return binding.scene_rect()
    finally:
        binding.close()
        binding.deleteLater()


def verify_ready(actor, source, avoid):
    assert actor.approach_state.point_ready
    assert actor.motion.reached and not actor.motion.busy
    assert actor.robot.body_yaw == 0
    target = actor.target_snapshot
    assert target.available and target.rect.contains(target.point)
    side = "r" if actor.approach_state.side == "left" else "l"
    assert actor.robot.hands[side] == "point"
    tip = actor.robot.finger_tip(side)
    error = math.hypot((tip-target.point).x(), (tip-target.point).y())
    assert error < .05
    # Broad head and torso envelopes include the attention head tilt.
    core = [actor.robot.mapRectToScene(QRectF(-79, -136, 158, 122)),
            actor.robot.mapRectToScene(QRectF(-41, -39, 82, 85))]
    for rect in (widget_scene_rect(actor, source), widget_scene_rect(actor, avoid)):
        assert not any(solid.intersects(rect) for solid in core)
    return {"command_id": actor.approach_state.command_id,
            "side": actor.approach_state.side, "point_ready": True,
            "finger_error": error, "core_clearance": True}


def native_masks(window, actor, *, include_target):
    rectangles = [actor.robot.sceneBoundingRect().adjusted(-8, -8, 8, 8)]
    if include_target:
        point = actor.target_snapshot.point
        assert point is not None
        rectangles.append(QRectF(point.x()-9, point.y()-9, 18, 18))
    offset = QPointF(actor.viewport().mapTo(window, QPoint()))
    return [actor.viewportTransform().mapRect(rect).translated(offset) for rect in rectangles]


def compare_native_buffer(baseline, image, window, masks):
    assert image.size() == baseline.size()
    dpr = image.width()/window.width()
    assert image.height()/window.height() == pytest.approx(dpr, abs=.01)
    changed_inside = 0
    outside = []
    outside_count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixel(x, y) == baseline.pixel(x, y):
                continue
            point = QPointF(x/dpr, y/dpr)
            if any(rect.contains(point) for rect in masks):
                changed_inside += 1
            else:
                outside_count += 1
                if len(outside) < 12:
                    outside.append([x, y])
    return {"changed_inside_current_pose": changed_inside,
            "changed_outside_current_pose": outside_count,
            "outside_examples": outside, "device_pixel_ratio": dpr}


def write_report(stem, report):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    (ARTIFACTS / f"{stem}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("base_scale", [1., 3.], ids=["normal", "full"])
def test_actual_approach_leaves_no_native_trails_after_flight_and_geometry_cancel(qtbot, base_scale):
    window, source, avoid = native_surface(qtbot, QPushButton)
    stem = f"buffer-base-scale-{int(base_scale)}"
    baseline = capture(window, stem, "baseline")
    original = (source.geometry(), avoid.geometry(), source.parentWidget(), avoid.parentWidget())
    clicks = []
    source.clicked.connect(lambda: clicks.append(True))
    actor = RobotActor(window, base_scale=base_scale)
    actor.timer.stop()
    report = {"base_scale": base_scale, "character_scale": actor.character_scale}
    region = [QRectF(source.rect())]
    try:
        actor.place(QPointF(160, 580))
        actor.show()
        accepted = actor.approach_and_point(source, avoid=(avoid,),
                                            region=lambda: QRectF(region[0]), speed=220)
        assert accepted.accepted and not accepted.point_ready
        report["flight_phases"] = run_to_ready(qtbot, actor)
        assert {"ignite", "accelerate", "brake", "settle"} <= set(report["flight_phases"])
        report["ready"] = verify_ready(actor, source, avoid)
        qtbot.wait(100)
        ready = capture(window, stem, "ready")
        report["ready_buffer"] = compare_native_buffer(
            baseline, ready, window, native_masks(window, actor, include_target=True))
        assert report["ready_buffer"]["changed_outside_current_pose"] == 0, report["ready_buffer"]
        assert report["ready_buffer"]["changed_inside_current_pose"] > 200
        position = actor.motion.position
        # Change committed region geometry without changing any baseline UI
        # pixels; the robot stays visible throughout cancellation and capture.
        region[0] = region[0].adjusted(1, 0, 0, 0)
        actor.advance_frame(.02)
        assert actor.approach_state.outcome == "geometry_changed"
        assert not actor.approach_state.point_ready and actor.point_target is None
        assert not actor.motion.busy and actor.motion.position == position
        actor.advance_frame(.25)
        qtbot.wait(100)
        assert actor.isVisible() and actor.motion.position == position
        cancelled = capture(window, stem, "cancelled")
        report["cancelled_buffer"] = compare_native_buffer(
            baseline, cancelled, window, native_masks(window, actor, include_target=False))
        assert report["cancelled_buffer"]["changed_outside_current_pose"] == 0, report["cancelled_buffer"]
        assert report["cancelled_buffer"]["changed_inside_current_pose"] > 200
        assert (source.geometry(), avoid.geometry(), source.parentWidget(), avoid.parentWidget()) == original
        assert source.isEnabled() and clicks == []
        report["original_widgets_unchanged"] = True
        report["result"] = "passed"
    except BaseException as error:
        report["result"] = "failed"
        report["error"] = repr(error)
        raise
    finally:
        try:
            write_report(stem, report)
        finally:
            actor.stop()


@pytest.mark.parametrize("base_scale", [1., 3.], ids=["normal", "full"])
def test_original_widget_receives_native_input_while_ready_and_after_cancel(qtbot, base_scale):
    window, source, avoid = native_surface(qtbot, QLineEdit)
    stem = f"input-base-scale-{int(base_scale)}"
    original = (source.geometry(), avoid.geometry(), source.parentWidget(), avoid.parentWidget())
    actor = RobotActor(window, base_scale=base_scale)
    actor.timer.stop()
    region = [QRectF(source.rect())]
    report = {"base_scale": base_scale, "character_scale": actor.character_scale}
    try:
        actor.place(QPointF(160, 580))
        actor.show()
        assert actor.approach_and_point(source, region=lambda: QRectF(region[0]), avoid=(avoid,), speed=220).accepted
        report["flight_phases"] = run_to_ready(qtbot, actor)
        report["ready"] = verify_ready(actor, source, avoid)
        assert actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        qtbot.waitUntil(lambda: QApplication.widgetAt(source.mapToGlobal(source.rect().center())) is source)
        qtbot.mouseClick(source, Qt.MouseButton.LeftButton)
        source.selectAll()
        qtbot.keyClicks(source, "typed while pointing")
        assert source.hasFocus() and source.text() == "typed while pointing"
        assert actor.approach_state.point_ready
        report["input_while_ready"] = {"text": source.text(), "focus": source.hasFocus(), "widget_at_is_original": True}
        qtbot.wait(100)
        capture(window, stem, "ready-input")
        region[0] = region[0].adjusted(1, 0, 0, 0)
        actor.advance_frame(.02)
        assert actor.approach_state.outcome == "geometry_changed"
        assert not actor.approach_state.point_ready and actor.point_target is None
        qtbot.waitUntil(lambda: QApplication.widgetAt(source.mapToGlobal(source.rect().center())) is source)
        qtbot.mouseClick(source, Qt.MouseButton.LeftButton)
        source.selectAll()
        qtbot.keyClicks(source, "typed after cancellation")
        actor.advance_frame(.02)
        assert source.hasFocus() and source.text() == "typed after cancellation"
        assert (source.geometry(), avoid.geometry(), source.parentWidget(), avoid.parentWidget()) == original
        assert source.isEnabled() and actor.isVisible()
        report["input_after_cancel"] = {"text": source.text(), "focus": source.hasFocus(), "widget_at_is_original": True}
        report["original_geometry_and_parents_unchanged"] = True
        qtbot.wait(100)
        capture(window, stem, "cancelled-input")
        report["result"] = "passed"
    except BaseException as error:
        report["result"] = "failed"
        report["error"] = repr(error)
        raise
    finally:
        try:
            write_report(stem, report)
        finally:
            actor.stop()
