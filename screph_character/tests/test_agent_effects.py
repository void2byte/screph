"""The character owns timing and eye projection. Painting consumes only a resolved frame."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath, QTransform

from screph_character import AgentEffectTarget, RobotActor


@pytest.fixture
def actor(qtbot):
    actor = RobotActor(overlay=False)
    qtbot.addWidget(actor)
    actor.timer.stop()
    actor.resize(880, 600)
    actor.place(QPointF(90, 120))
    yield actor
    actor.stop()


def target(kind, x=230):
    rect = QRectF(x, 150, 180, 110)
    path = QPainterPath()
    path.addRect(rect)
    return AgentEffectTarget(kind, rect, (path,), proposed=True)


@pytest.mark.parametrize("kind", ["laser", "scan", "analyze", "pulse"])
def test_follow_real_pose_without_reset_and_expire(actor, kind):
    current = target(kind)
    actor.show_agent_effect("work", lambda: current)
    actor.advance_frame(.38)
    frame = actor.agent_effects.frame
    assert frame and frame.kind == kind and 0 < frame.progress < 1 and frame.proposed
    assert frame.eyes == actor.robot.eye_positions() and frame.eyes[0] != frame.eyes[1]
    damage = frame.damage(QTransform())
    assert damage.contains(frame.tip.toPoint())
    if kind != "pulse":
        assert damage.contains(frame.eyes[0].toPoint())
    if kind == "laser":
        assert frame.tip == frame.trace.currentPosition()
        assert frame.tip.y() == 150 and 230 < frame.tip.x() < 410
    if kind == "scan":
        assert frame.target.width() == frame.target.height()
    current = target(kind, x=450)
    actor.show_agent_effect("work", lambda: current)
    actor.advance_frame(.06)
    assert actor.agent_effects.frame.tip.x() >= 450
    assert actor.agent_effects.frame.progress > frame.progress
    actor.advance_frame(3.)
    assert actor.agent_effects.frame is None and actor._foreground_region.isEmpty()
    actor.show_agent_effect("work", lambda: current)
    actor.advance_frame(.25)
    assert actor.agent_effects.frame is None


def test_no_stale_overlay_between_targets_or_after_clear(actor):
    current = target("laser")
    actor.show_agent_effect("a", lambda: current)
    actor.advance_frame(.15)
    assert actor.agent_effects.frame
    current = None
    actor.advance_frame(.03)
    assert actor.agent_effects.frame is None and actor._foreground_region.isEmpty()
    assert actor.agent_effects.aim is None
    board = QRectF(220, 120, 200, 150)
    actor.show_agent_effect("b", lambda: replace(target("scan"), board=board, label="Кадр 8"))
    actor.advance_frame(.26)
    assert actor.agent_effects.frame.label == "Кадр 8"
    assert actor._foreground_region.contains(board.topLeft().toPoint())
    actor.clear_look()
    assert actor.agent_effects.frame is None and actor._foreground_region.isEmpty()


def test_scale_turn_and_look_are_in_the_eye_position(actor):
    robot = actor.robot
    robot.head_yaw = robot.head_pitch = robot.face_tilt = 0.
    robot.look = QPointF()
    robot.expression = replace(robot.expression, head_bob=0., head_yaw=0., head_tilt=0.)
    centres = robot.eye_positions()
    assert centres[0] == robot.mapToScene(QPointF(-22, -87))
    robot.head_yaw = .7
    robot.face_tilt = 11.
    robot.look = QPointF(3, -1)
    actor.show_agent_effect("b", lambda: target("scan"))
    actor.agent_effects.advance(.25)
    actor.agent_effects.project(robot)
    assert actor.agent_effects.frame.eyes == robot.eye_positions() != centres
