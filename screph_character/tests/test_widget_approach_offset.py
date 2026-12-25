"""Offscreen reconstruction of S0 geometry, real actor contact and cancellation.

Rectangular stand-ins reproduce captured world solids; these images qualify the
character component at those coordinates, not the native Screph application.
"""
from dataclasses import asdict
import json
import math
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QFrame, QLabel, QWidget

from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import Rect, body_rect, colliding


ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts" / "approach-offset-components"
# Exact rectangles from diagnostic S0, excluding no observed solid.
SAVED_SOLIDS = (
    ("search", (0, 23, 186, 24)), ("login", (241, 412, 127, 35)),
    ("scrollbar", (196, 67, 14, 534)), ("refresh", (376, 412, 194, 35)),
    ("agent", (1211, 731, 45, 23)), ("help", (186, 23, 24, 23)),
    ("feedback", (1256, 0, 24, 23)),
)


@pytest.fixture(params=[1, 3], ids=["scale-third", "scale-one"])
def shifted_surface(qtbot, request):
    factor = request.param
    window = QWidget()
    window.resize(1280 * factor, 756 * factor)
    window.setStyleSheet("background: #fafafa;")
    qtbot.addWidget(window)
    target = QLabel("Настройки трея", window)
    target.setObjectName("fullNavigationRow")
    target.setGeometry(0, 265 * factor, 196 * factor, 36 * factor)
    # The Windows offscreen plugin can omit system-font discovery. Load the OS
    # font for readable component evidence; no asset is copied into the package.
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    family = "sans-serif"
    if font_path.is_file():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            family = families[0]
    target.setStyleSheet(f"background: #e5edf4; color: #17232c; font-family: '{family}'; font-size: {13 * factor}px; padding-left: {18 * factor}px;")
    solids = {}
    for name, rect in SAVED_SOLIDS:
        widget = QFrame(window)
        widget.setObjectName("recorded-" + name)
        widget.setProperty("robotObstacle", True)
        widget.setGeometry(*(round(value * factor) for value in rect))
        widget.setStyleSheet("background: #c4c7cb; border: 1px solid #969ba1;")
        solids[name] = widget
    actor = RobotActor(window, base_scale=factor)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(640 * factor, 460 * factor))
    actor.advance_frame(0)
    region = [QRectF(target.rect())]
    command = actor.approach_and_point(target, region=lambda: QRectF(region[0]), speed=240 * factor)
    assert command.accepted and command.side == "right"
    assert actor.approach.candidate.feet.x == pytest.approx(688 / 3 * factor)
    yield window, actor, target, solids, region, factor
    actor.stop()


def settle(actor):
    for _ in range(1800):
        actor.advance_frame(.02)
        if actor.approach_state.point_ready:
            return
        assert actor.approach_state.outcome is None, actor.approach_state
    pytest.fail("Adjusted approach did not reach ready")


def test_shifted_actor_exact_contact_and_rendered_scrollbar_neighbourhood(shifted_surface):
    window, actor, target, solids, _, factor = shifted_surface
    settle(actor)
    tip = actor.robot.finger_tip("l")
    point = actor.target_snapshot.point
    error = math.hypot(tip.x() - point.x(), tip.y() - point.y())
    assert error < .05
    assert actor.target_snapshot.rect == QRectF(0, 265 * factor, 196 * factor, 36 * factor)
    world = actor.world.snapshot()
    assert len(world.obstacles) == len(SAVED_SOLIDS)
    assert not colliding(actor.motion.position, actor.body, world)
    candidate = actor.approach.candidate
    full_target = Rect(0, 265 * factor, 196 * factor, 301 * factor)
    assert all(not rect.intersects(full_target) for rect in candidate.core)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    stem = "scale-third" if factor == 1 else "scale-one"
    image = window.grab().toImage()
    assert image.save(str(ARTIFACTS / (stem + "-ready.png")))
    dpr = image.width() / window.width()
    crop = QRect(round(0 * dpr), round(225 * factor * dpr),
                 round(315 * factor * dpr), round(135 * factor * dpr))
    assert image.copy(crop).save(str(ARTIFACTS / (stem + "-detail.png")))
    scrollbar = next(obstacle for obstacle in world.obstacles if obstacle.key.startswith("recorded-scrollbar:"))
    report = {
        "scope": "Offscreen Qt component with exact recorded rectangle stand-ins; not native S0",
        "character_scale": actor.character_scale, "geometry_factor": factor,
        "command": asdict(actor.approach_state), "candidate": asdict(candidate),
        "body": asdict(body_rect(actor.motion.position, actor.body)),
        "scrollbar": asdict(scrollbar), "finger_error": error,
        "conservative_head_envelope_intersects_scrollbar": candidate.core[0].intersects(scrollbar.rect),
        "conservative_arm_envelopes_intersect_scrollbar": any(rect.intersects(scrollbar.rect) for rect in candidate.arms),
        "whole_paint_world_clearance_claimed": False,
        "angles": dict(actor.robot.angles), "head_yaw": actor.robot.head_yaw,
        "face_tilt": actor.robot.face_tilt, "world": asdict(world),
        "ready_png": stem + "-ready.png", "detail_png": stem + "-detail.png",
    }
    (ARTIFACTS / (stem + ".json")).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("phase", ["moving", "ready"])
def test_shifted_command_region_change_cancels_without_new_placement(shifted_surface, phase):
    _, actor, _, _, region, _ = shifted_surface
    if phase == "ready":
        settle(actor)
    else:
        actor.advance_frame(.1)
    position, command_id = actor.motion.position, actor.approach_state.command_id
    region[0] = region[0].adjusted(1, 0, 0, 0)
    actor.advance_frame(0)
    assert actor.approach_state.command_id == command_id
    assert actor.approach_state.outcome == "geometry_changed"
    assert actor.approach_state.phase == "cancelled"
    assert not actor.motion.busy and actor.point_target is None
    actor.advance_frame(.25)
    assert actor.motion.position == position


def test_late_scrollbar_overlap_cancels_ready_without_repositioning(shifted_surface):
    _, actor, _, solids, _, factor = shifted_surface
    settle(actor)
    position = actor.motion.position
    thumb = solids["scrollbar"]
    thumb.resize(thumb.width() + factor, thumb.height())
    actor.advance_frame(0)
    assert actor.approach_state.outcome == "blocked"
    assert not actor.approach_state.point_ready and actor.point_target is None
    actor.advance_frame(.25)
    assert actor.motion.position == position
