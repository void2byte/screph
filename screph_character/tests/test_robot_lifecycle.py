"""Exercise actor integration, real power control and transparent backing store."""

import pytest

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget

from screph_character.robot_actor import RobotActor


def advance_until(actor, predicate, limit=300):
    for _ in range(limit):
        actor.advance_frame(1/30)
        if predicate():
            return
    raise AssertionError("Animation did not reach expected state")


def test_power_cancels_flight_and_gates_commands_without_stale_point(qtbot):
    host = QWidget(); host.resize(700, 500); qtbot.addWidget(host)
    actor = RobotActor(host, powered=False); actor.timer.stop()
    host.show(); actor.show(); qtbot.waitExposed(host)
    actor.place(QPointF(350, 380))
    start = QPointF(actor.robot.pos())
    actor.walk_to(QPointF(350, 160))
    actor.point_at(lambda: QPointF(300, 200))
    assert not actor.motion.busy and actor.point_target is None
    actor.set_power(True)
    advance_until(actor, lambda: actor.power.powered)
    actor.walk_to(QPointF(350, 160), speed=160)
    advance_until(actor, lambda: actor.motion.frame.flight_phase == "accelerate")
    assert actor.robot.thrust > 0 and actor.robot.pos() != start
    actor.set_power(False)
    stopped = QPointF(actor.robot.pos())
    advance_until(actor, lambda: actor.power.state == "off")
    actor.wave(); actor.jump_to(QPointF(100, 100))
    for _ in range(40): actor.advance_frame(1/30)
    assert actor.robot.pos() == stopped
    assert actor.robot.thrust == 0 and actor.mode == "idle" and not actor.busy
    actor.set_power(True)
    advance_until(actor, lambda: actor.power.powered)
    assert not actor.motion.busy
    actor.stop()


def test_stopped_overlay_does_not_process_later_host_events(qtbot, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    host = QWidget()
    host.resize(700, 500)
    qtbot.addWidget(host)
    actor = RobotActor(host)
    actor.stop()
    monkeypatch.setattr(actor.relocation, "cancel", lambda: pytest.fail("Stopped actor handled its host"))
    QCoreApplication.sendEvent(host, QEvent(QEvent.Type.Hide))
    QCoreApplication.sendEvent(host, QEvent(QEvent.Type.Close))


def test_preview_power_button_and_flight_scene(qtbot):
    from screph_character.demos.preview import Playground
    window = Playground(); qtbot.addWidget(window); window.show()
    qtbot.waitExposed(window)
    qtbot.wait(130)  # Initial preview reset is an existing deferred layout action.
    window.actor.timer.stop(); window.arena.timer.stop()
    assert window.scene_combo.currentData() == "jetpack"
    actor = window.actor
    qtbot.mouseClick(window.power_button, Qt.MouseButton.LeftButton)
    assert actor.power.state == "stopping" and not window.power_button.isEnabled()
    advance_until(actor, lambda: actor.power.state == "off")
    assert window.power_button.isEnabled()
    stopped = actor.motion.position
    window.arena.advance_scene(10)
    assert actor.motion.position == stopped and not actor.motion.busy
    qtbot.mouseClick(window.power_button, Qt.MouseButton.LeftButton)
    advance_until(actor, lambda: actor.power.powered)
    assert actor.motion.busy and window.power_button.isEnabled()
    phases = set()
    for _ in range(350):
        window.arena.advance_scene(1/30)
        actor.advance_frame(1/30)
        phases.add(actor.motion.frame.flight_phase)
        if not window.arena.scene_running: break
    assert {"accelerate", "brake", "settle"} <= phases
    assert window.arena.flight_leg == 1 and not window.arena.scene_running
    window.close()


def test_crt_shutdown_removes_character_and_flame_from_native_backing_store(qtbot):
    host = QWidget(); host.resize(520, 450); qtbot.addWidget(host)
    palette = host.palette(); palette.setColor(QPalette.ColorRole.Window, QColor("#182630"))
    host.setPalette(palette); host.setAutoFillBackground(True)
    host.show(); host.raise_(); host.activateWindow(); qtbot.waitExposed(host)
    qtbot.wait(100)
    screen = host.screen()
    clean = screen.grabWindow(int(host.winId())).toImage()
    assert not clean.isNull()
    actor = RobotActor(host); actor.timer.stop(); actor.place(QPointF(260, 340)); actor.show()
    actor.walk_to(QPointF(260, 120), speed=140)
    advance_until(actor, lambda: actor.motion.frame.flight_phase == "accelerate")
    qtbot.wait(100)
    assert screen.grabWindow(int(host.winId())).toImage() != clean
    actor.set_power(False)
    advance_until(actor, lambda: actor.power.state == "off")
    qtbot.wait(100)
    assert screen.grabWindow(int(host.winId())).toImage() == clean
    actor.stop()
