"""Host-coordinate zoom parity, overhead grip, source lifecycle and native damage."""
import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLineEdit, QScrollArea, QVBoxLayout, QWidget
from shiboken6 import delete

from screph_character.presentation.zoom import ElementZoom
from screph_character.robot_actor import RobotActor


@pytest.fixture
def zoom_surface(qtbot):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    source = QLineEdit("Live source", host)
    source.setGeometry(320, 150, 180, 36)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    host.raise_()
    qtbot.waitExposed(host)
    actor.place(QPointF(160, 480))
    yield host, source, actor
    actor.stop()


def rect_values(rect):
    return rect.x(), rect.y(), rect.width(), rect.height()


def test_same_element_path_with_and_without_character_and_above_head(zoom_surface):
    host, source, actor = zoom_surface
    original_geometry, original_parent = source.geometry(), source.parentWidget()
    plain, carried = ElementZoom(host), ElementZoom(host, actor)
    assert plain.start(source, scale=2.5, interactive=True)
    plain.set_live(False)
    assert carried.start(source, scale=2.5, interactive=True)
    actor.advance_frame(.55)
    assert carried.state == "grip"
    assert carried.element_rect == QRectF(original_geometry)
    actor.advance_frame(.25)
    assert carried.state == "lift"
    for _ in range(10):
        plain.advance_frame(.1)
        actor.advance_frame(.1)
        assert rect_values(carried.element_rect) == pytest.approx(rect_values(plain.element_rect))
        assert carried.current_scale == pytest.approx(plain.current_scale)
    assert carried.state == plain.state == "hold"
    assert carried.element_rect.center() == QRectF(host.rect()).center()
    assert actor.presentation.external is carried
    assert actor.robot.scale() == pytest.approx(actor.character_scale*2.5)
    head_top = actor.robot.mapToScene(QPointF(0, -120))
    item_rect = carried.item.mapRectToScene(carried.item.rect)
    assert actor.presentation.hands.isVisible()
    assert actor.presentation.hands.zValue() > carried.item.zValue()
    assert item_rect.bottom() < head_top.y()
    for side in ("l", "r"):
        wrist = actor.robot.mapToScene(actor.robot.wrist(side))
        assert wrist.y() == pytest.approx(item_rect.bottom(), abs=1e-6)
    assert source.geometry() == original_geometry and source.parentWidget() is original_parent
    assert source.isEnabled() and source.isVisible()
    source.setText("Edited while zoomed")
    actor.advance_frame(.3)
    plain.advance_frame(.3)
    carried.finish()
    plain.finish()
    for _ in range(8):
        actor.advance_frame(.1)
        plain.advance_frame(.1)
        assert rect_values(carried.element_rect) == pytest.approx(rect_values(plain.element_rect))
    assert not carried.busy and not plain.busy
    assert actor.robot.arm_reach == 1.
    assert actor.robot.scale() == actor.character_scale
    assert not actor.robot.holding and not actor.presentation.busy
    assert source.text() == "Edited while zoomed" and source.geometry() == original_geometry
    plain.close()
    carried.close()


def test_rapid_scale_and_pause_reapply_owned_pose(zoom_surface):
    host, source, actor = zoom_surface
    zoom = ElementZoom(host, actor)
    assert zoom.start(source, interactive=True)
    actor.advance_frame(1.8)
    assert zoom.state == "hold"
    zoom.set_paused(True)
    rect, position, scale = QRectF(zoom.element_rect), QPointF(actor.robot.pos()), actor.robot.scale()
    actor.advance_frame(10.)
    assert zoom.element_rect == rect and actor.robot.pos() == position and actor.robot.scale() == scale
    zoom.set_paused(False)
    assert zoom.set_scale(3.)
    actor.advance_frame(.1)
    current = QRectF(zoom.element_rect)
    assert zoom.set_scale(2.2)
    assert zoom.element_rect == current
    actor.advance_frame(.8)
    assert zoom.current_scale == pytest.approx(2.2)
    assert zoom.element_rect.center() == QRectF(host.rect()).center()
    assert zoom.set_scale(1.)
    actor.advance_frame(.8)
    assert not zoom.busy and not actor.presentation.busy
    zoom.close()


@pytest.mark.parametrize("reason", ["destroy", "move", "host_close", "actor_stop", "ordinary_command"])
def test_immediate_teardown_releases_overlay_and_rig(zoom_surface, reason):
    host, source, actor = zoom_surface
    zoom = ElementZoom(host, actor)
    assert zoom.start(source, interactive=True)
    actor.advance_frame(1.8)
    item = zoom.item
    if reason == "destroy":
        delete(source)
    elif reason == "move":
        source.move(350, 160)
    elif reason == "host_close":
        host.close()
    elif reason == "actor_stop":
        actor.stop()
    else:
        actor.gesture("wave")
    assert not zoom.busy
    assert zoom.item is None and not item.isVisible() and item.scene() is None
    assert actor.robot.arm_reach == 1. and actor.robot.scale() == actor.character_scale
    assert actor.presentation.external is None
    zoom.close()


def test_no_character_replacement_roundtrip_and_source_destruction(zoom_surface):
    host, source, actor = zoom_surface
    actor.hide()
    zoom = ElementZoom(host)
    assert zoom.start(source, interactive=True)
    zoom.set_live(False)
    zoom.advance_frame(1.)
    assert zoom.start(source, scale=3., hold_seconds=.1, seconds=.1)
    zoom.set_live(False)
    assert zoom.view.isVisible()
    zoom.advance_frame(.6)
    assert not zoom.busy and not zoom.view.isVisible()
    assert zoom.start(source, interactive=True)
    zoom.set_live(False)
    delete(source)
    assert not zoom.busy and not zoom.view.isVisible()
    zoom.close()


def test_nested_scroll_invalidates_source(zoom_surface, qtbot):
    host, source, actor = zoom_surface
    scroll = QScrollArea(host)
    scroll.setGeometry(10, 10, 250, 450)
    content = QWidget()
    layout = QVBoxLayout(content)
    edits = []
    for i in range(35):
        edit = QLineEdit(str(i))
        layout.addWidget(edit)
        edits.append(edit)
    scroll.setWidget(content)
    scroll.show()
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().maximum() > 0)
    zoom = ElementZoom(host, actor)
    assert zoom.start(edits[0], interactive=True)
    actor.advance_frame(1.8)
    scroll.verticalScrollBar().setValue(50)
    assert not zoom.busy
    zoom.close()


def _native_pixels(host):
    image = host.screen().grabWindow(int(host.winId())).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    assert not image.isNull()
    return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()*4].copy()


@pytest.mark.parametrize("with_actor", [False, True])
def test_zoom_native_old_new_damage_without_waiting_for_event_queue(zoom_surface, qtbot, qapp, with_actor):
    if qapp.platformName().lower() in {"offscreen", "minimal"}:
        pytest.skip("Native backing-store check requires a visible desktop")
    host, source, actor = zoom_surface
    source.setCursorPosition(0)
    source.clearFocus()
    host.activateWindow()
    zoom = ElementZoom(host, actor if with_actor else None)
    if not with_actor:
        actor.hide()
    assert zoom.start(source, interactive=True)
    zoom.set_live(False)
    for index in range(8):
        for _ in range(3):
            (actor.advance_frame if with_actor else zoom.advance_frame)(.1)
        host.grab()  # Force source rendering before posted paints; never inspect pixels.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
        before = _native_pixels(host)
        host.repaint()
        source.repaint()
        zoom.view.viewport().repaint()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
        after = _native_pixels(host)
        delta = np.abs(before.astype(np.int16)-after.astype(np.int16))
        assert np.count_nonzero(delta > 3) == 0, f"Frame {index} retains stale native pixels"
    zoom.close()

