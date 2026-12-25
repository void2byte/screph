"""Focused checks for the package character, its logo motion and ghost regression."""
import math


from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from screph_character.logo_motion import LogoMotion
from screph_character.robot_actor import RobotActor


def test_logo_animation_keeps_phases_and_reduces_shape_changes():
    motion = LogoMotion()
    samples = [motion.node(0, i/20)["width"] for i in range(161)]
    assert max(samples)-min(samples) > .10
    assert min(samples) >= .94-1e-6 and max(samples) <= 1.06+1e-6
    assert motion.node(0, 1.0)["width"] != motion.node(1, 1.0)["width"]
    assert motion.node(0, 4.0)["width"] == motion.node(0, 0.0)["width"]


def test_repeated_actors_read_logo_once_without_sharing_mutable_motion(monkeypatch):
    from screph_character import logo_motion
    from dataclasses import FrozenInstanceError
    import pytest

    logo_motion._logo_curves.cache_clear()
    parse = logo_motion.ET.parse
    reads = []
    def counted_parse(path):
        reads.append(path)
        return parse(path)
    monkeypatch.setattr(logo_motion.ET, 'parse', counted_parse)
    try:
        first, second = LogoMotion(amplitude=.18), LogoMotion(amplitude=.5)
        assert reads == [logo_motion.SOURCE]
        assert first.node(0, 1.)['width'] != second.node(0, 1.)['width']
        first.amplitude = 0.
        assert first.node(0, 1.)['width'] == 1.
        assert second.node(0, 1.)['width'] != 1.
        with pytest.raises(TypeError):
            first.nodes[0]['width'] = first.nodes[0]['height']
        with pytest.raises(FrozenInstanceError):
            first.nodes[0]['width'].duration = 0.
    finally:
        logo_motion._logo_curves.cache_clear()


def test_index_finger_reaches_a_live_target(qtbot):
    host = QWidget(); host.resize(850, 520); qtbot.addWidget(host)
    actor = RobotActor(host)
    host.show(); actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(410,270))
    actor.support.force_hover()
    target = QPointF(410,270)+QPointF(-100,-50)*actor.robot.scale()
    actor.point_at(lambda: target)
    qtbot.waitUntil(lambda: actor.robot.hands["l"] == "point")
    error = actor.robot.finger_tip("l")-target
    assert math.hypot(error.x(),error.y()) < .05
    target.setY(target.y()+2)
    qtbot.waitUntil(lambda: abs(actor.robot.finger_tip("l").y()-target.y())<.05)
    actor.stop()
    assert not actor.timer.isActive()


def test_drop_recolors_new_body(qtbot):
    host=QWidget(); host.resize(800,520); qtbot.addWidget(host)
    actor=RobotActor(host,overlay=False); actor.setGeometry(host.rect())
    actor.place(QPointF(400,270))
    host.show(); actor.show()
    qtbot.waitExposed(host)
    mime=QMimeData(); mime.setColorData(QColor("#eceeef"))
    position=actor.mapFromScene(actor.robot.mapToScene(QPointF(0,15)))
    events=[QDragEnterEvent(position,Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier),
            QDragMoveEvent(position,Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier),
            QDropEvent(QPointF(position),Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)]
    for event in events:
        QApplication.sendEvent(actor.viewport(),event)
    assert actor.robot.shell.name()=="#eceeef"
    actor.stop()


def test_departed_robot_leaves_no_pixels_in_native_window(qtbot):
    host=QWidget(); host.setWindowTitle("Screph robot repaint regression")
    host.resize(900,520)
    palette=host.palette(); palette.setColor(QPalette.ColorRole.Window,QColor("#edeff1"))
    host.setPalette(palette); host.setAutoFillBackground(True)
    qtbot.addWidget(host); host.show(); host.raise_(); host.activateWindow()
    qtbot.waitExposed(host)
    # Native-window capture reads the backing store, unlike QWidget.grab(),
    # which could repair stale pixels by triggering a new complete render.
    screen=host.screen()
    qtbot.wait(100)  # Windows compositor presents the exposed client area.
    clean=screen.grabWindow(int(host.winId())).toImage()
    assert not clean.isNull(), "A visible Windows session is required for the ghost regression"
    actor=RobotActor(host); actor.show()
    actor.place(QPointF(215,260))
    actor.support.force_hover()
    qtbot.wait(100)
    populated=screen.grabWindow(int(host.winId())).toImage()
    scale=clean.width()/host.width()
    region=QRect(round(60*scale),round(100*scale),round(310*scale),round(330*scale))

    def different(image):
        return sum(image.pixel(x,y)!=clean.pixel(x,y)
                   for y in range(region.top(),region.bottom()+1)
                   for x in range(region.left(),region.right()+1))

    assert different(populated)>1000, "Capture must actually contain the initial character"
    actor.jump_to(QPointF(685,260),seconds=.18)
    qtbot.waitUntil(lambda: not actor.busy and abs(actor.robot.x()-685)<.01)
    actor.timer.stop()
    qtbot.wait(100)
    departed=screen.grabWindow(int(host.winId())).toImage()
    assert different(departed)==0, "Old head/limbs remained in the native window backing store"
    actor.stop()
