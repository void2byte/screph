"""Animation must not repaint unrelated controls under the transparent view."""
import os

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QCursor, QImage, QPainterPath, QPalette
from PySide6.QtWidgets import QListWidget, QPushButton, QScrollArea, QTreeView, QWidget

from screph_character.agent_effects import AgentEffectTarget
from screph_character.robot_actor import RobotActor
from screph_character.attention import TargetSnapshot


class PaintCounter(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.paints = 0
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Paint:
            self.paints += 1
        return False


def test_idle_character_does_not_repaint_distant_controls(qtbot):
    host = QWidget()
    host.resize(900, 600)
    distant = QPushButton("Distant control", host)
    distant.setGeometry(650, 50, 180, 40)
    counter = PaintCounter(distant)
    qtbot.addWidget(host)
    host.show()
    actor = RobotActor(host)
    actor.timer.stop()
    actor.place(QPointF(150, 400))
    actor.show()
    try:
        qtbot.waitExposed(host)
        qtbot.wait(30)
        counter.paints = 0
        for _ in range(12):
            actor.advance_frame(1/30)
            qtbot.wait(2)
        assert counter.paints == 0, "Animation repainted a control outside its damage region"
    finally:
        actor.stop()


def test_flight_seldom_repaints_distant_controls(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(900, 600)
    distant = QPushButton("Distant control", host)
    distant.setGeometry(650, 50, 180, 40)
    counter = PaintCounter(distant)
    host.show()
    actor = RobotActor(host)
    actor.timer.stop()
    actor.place(QPointF(150, 400))
    actor.show()
    try:
        qtbot.waitExposed(host)
        qtbot.wait(30)
        counter.paints = 0
        for step in range(40):
            actor.place(QPointF(150 + 4 * step, 400))
            QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
        # A mask cut to the exact pose changes on every step, and so does the whole host.
        assert counter.paints <= 10
    finally:
        actor.stop()


def test_diagonal_pointer_does_not_damage_its_whole_bounding_box(qtbot):
    host = QWidget()
    host.resize(900, 600)
    qtbot.addWidget(host)
    host.show()
    actor = RobotActor(host)
    actor.timer.stop()
    try:
        actor.place(QPointF(150, 450))
        actor.point_target = lambda: QPointF(800, 50)
        actor.target_snapshot = TargetSnapshot("diagonal", QPointF(800, 50))
        actor._point_rendered = True
        actor._update_foreground()
        damage = actor._foreground_region
        assert damage.contains(actor.mapFromScene(QPointF(800, 50)))
        assert damage.contains(actor.mapFromScene(actor.robot.finger_tip(actor.point_side)))
        assert not damage.contains(QPoint(780, 430)), "A thin diagonal dirtied the empty corner of its bounds"
        actor._clear_point_target()
        assert actor._foreground_region.isEmpty()
    finally:
        actor.stop()


def test_departed_overlay_does_not_invalidate_its_previous_host(qtbot, monkeypatch):
    from screph_character.overlay_repaint import update_underlay

    host, replacement = QWidget(), QWidget()
    qtbot.addWidget(host)
    qtbot.addWidget(replacement)
    host.resize(900, 600)
    actor = RobotActor(host)
    actor.timer.stop()
    actor.setParent(replacement)
    queried = []
    monkeypatch.setattr(actor.world, "children_near", lambda *args: queried.append(args) or ())
    try:
        update_underlay(actor, actor.mask())
        assert queried == []
    finally:
        actor.stop()


@pytest.mark.parametrize("view_type", [QListWidget, QTreeView])
def test_local_overlay_damage_updates_item_view_backing_store(qtbot, view_type):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(900, 600)
    view = view_type(host)
    view.setGeometry(50, 50, 760, 420)
    host.show()
    counter = PaintCounter(view.viewport())
    actor = RobotActor(host)
    actor.timer.stop()
    try:
        actor.place(QPointF(220, 330))
        actor.show()
        qtbot.waitExposed(host)
        qtbot.wait(40)
        counter.paints = 0
        actor.place(QPointF(450, 270))
        qtbot.waitUntil(lambda: counter.paints > 0)
        assert actor.relocate_to(QPointF(650, 220), style="boost", seconds=.5)
        actor.advance_frame(.05)
        qtbot.wait(15)
    finally:
        actor.stop()


@pytest.mark.parametrize("kind", ["flight", "laser", "scan", "analyze", "pulse"])
@pytest.mark.parametrize("widget_surfaces", [False, True])
def test_character_and_its_light_leave_no_trail_over_an_opaque_viewport(qtbot, qapp, widget_surfaces, kind):
    if qapp.platformName() != "offscreen":
        pytest.skip("Only the offscreen platform returns the backing store of a window without showing it")
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(700, 480)
    area = QScrollArea(host)
    area.setGeometry(0, 30, 700, 450)
    area.viewport().setAutoFillBackground(True)
    host.show()
    qtbot.waitExposed(host)

    def pixels():
        for _ in range(3):
            QCoreApplication.processEvents()
        image = host.screen().grabWindow(host.winId()).toImage().convertToFormat(QImage.Format.Format_RGB32)
        return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[..., :3].copy()

    clean = pixels()
    actor = RobotActor(host, base_scale=.88, widget_surfaces=widget_surfaces)
    actor.timer.stop()
    actor.show()
    try:
        actor.place(QPointF(520, 300))
        if kind != "flight":
            outline = QPainterPath()
            outline.addRect(QRectF(90, 110, 180, 120))
            target = AgentEffectTarget(kind, QRectF(80, 100, 220, 150), (outline,))
            actor.show_agent_effect(kind, lambda: target)
        lit = False
        for step in range(60):
            if kind == "flight":
                actor.place(QPointF(520 - 7 * step, 300 - 3 * step))
            actor.advance_frame(.05)
            lit = lit or np.any(pixels() != clean)
        assert lit, "The scene never reached the backing store"
        actor.hide()
        # Hiding clears what the overlay covers now, not what it left on the way.
        assert np.array_equal(pixels(), clean)
    finally:
        actor.stop()


@pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM", "").lower() in {"offscreen", "minimal"},
                    reason="Native backing store required; widget.grab would hide stale pixels")
@pytest.mark.parametrize("style", ["boost", "teleport"])
def test_fast_travel_clears_departed_flames_and_crt_light(qtbot, style):
    host = QWidget()
    host.resize(900, 600)
    palette = host.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#182630"))
    host.setPalette(palette)
    host.setAutoFillBackground(True)
    qtbot.addWidget(host)
    host.show()
    host.raise_()
    host.activateWindow()
    qtbot.waitExposed(host)
    QCursor.setPos(host.mapToGlobal(QPoint(-30, -30)))
    qtbot.wait(100)

    def pixels():
        image = host.screen().grabWindow(int(host.winId())).toImage().convertToFormat(
            QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
            image.height(), image.bytesPerLine())[:, :image.width()*4].reshape(
            image.height(), image.width(), 4).copy()

    baseline = pixels()
    actor = RobotActor(host)
    actor.timer.stop()
    actor.place(QPointF(180, 390))
    actor.show()
    try:
        assert actor.relocate_to(QPointF(710, 280), seconds=.8, style=style)
        for _ in range(12):
            actor.advance_frame(.08)
            qtbot.wait(25)
            image = pixels()
            changed = np.any(image != baseline, axis=2)
            allowed = np.zeros(changed.shape, dtype=bool)
            scale = image.shape[1]/host.width()
            for item in actor.stage.items():
                if not item.isVisible():
                    continue
                rect = actor.viewportTransform().mapRect(item.sceneBoundingRect()).adjusted(-4, -4, 4, 4)
                left, top = max(0, int(rect.left()*scale)), max(0, int(rect.top()*scale))
                right, bottom = int(rect.right()*scale)+1, int(rect.bottom()*scale)+1
                allowed[top:bottom, left:right] = True
            assert not np.any(changed & ~allowed), "Departed flame, robot or CRT effect left a native trail"
        assert not actor.relocation.active
        assert np.count_nonzero(changed) > 100
        # At the end, independently verify that the mask did not crop the pose.
        # Do this only after all native trail checks: a fresh unmasked repaint
        # must not repair the backing store between those checks.
        actor.clearMask()
        qtbot.wait(30)
        assert np.array_equal(image, pixels()), "The overlay mask clipped visible artwork"
    finally:
        actor.stop()
