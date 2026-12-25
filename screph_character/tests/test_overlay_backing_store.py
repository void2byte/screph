"""Nested UI must erase old artwork even before a complete GUI event turn."""
import os

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QPalette
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from screph_character.robot_actor import RobotActor


pytestmark = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() in {"offscreen", "minimal"},
    reason="Native backing-store qualification requires a visible desktop",
)


@pytest.fixture
def nested_surface(qtbot, qapp):
    if qapp.platformName().lower() in {"offscreen", "minimal"}:
        pytest.skip("Native screen pixels required")
    host = QWidget()
    host.setWindowTitle("Screph nested overlay backing-store regression")
    host.resize(960, 680)
    host.setAutoFillBackground(True)
    palette = host.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#233445"))
    host.setPalette(palette)
    layout = QVBoxLayout(host)
    layout.addWidget(QLabel("Nested controls and a scrolling viewport", host))
    tabs = QTabWidget(host)
    layout.addWidget(tabs)
    page = QWidget(tabs)
    tabs.addTab(page, "Controls")
    tabs.addTab(QWidget(tabs), "Inactive")
    page_layout = QVBoxLayout(page)
    scroll = QScrollArea(page)
    scroll.setWidgetResizable(True)
    page_layout.addWidget(scroll)
    content = QWidget()
    rows = QVBoxLayout(content)
    for row in range(24):
        frame = QFrame(content)
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        frame.setMinimumHeight(64)
        line = QHBoxLayout(frame)
        line.addWidget(QLabel(f"Row {row:02}: striped reference", frame))
        line.addWidget(QPushButton(f"Action {row:02}", frame))
        edit = QLineEdit(f"Stable text {row:02}", frame)
        edit.setReadOnly(True)
        edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        line.addWidget(edit)
        combo = QComboBox(frame)
        combo.addItems([f"Mode {row:02}", "Alternate"])
        line.addWidget(combo)
        rows.addWidget(frame)
    scroll.setWidget(content)
    qtbot.addWidget(host)
    host.show()
    host.raise_()
    host.activateWindow()
    host.clearFocus()
    qtbot.waitExposed(host)
    QCursor.setPos(host.mapToGlobal(QPoint(-30, -30)))
    qtbot.wait(150)
    actor = RobotActor(host)
    actor.timer.stop()
    actor.place(QPointF(140, 480))
    actor.show()
    actor.raise_()
    qtbot.wait(80)
    yield host, scroll, actor
    actor.stop()


def native_pixels(host):
    image = host.screen().grabWindow(int(host.winId())).toImage().convertToFormat(
        QImage.Format.Format_RGBA8888)
    assert not image.isNull()
    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
        image.height(), image.bytesPerLine())[:, :image.width()*4].reshape(
        image.height(), image.width(), 4).copy()
    return image, pixels


def assert_current_native_buffer(surface, qtbot, tmp_path, label, scroll_value):
    host, scroll, actor = surface
    bar = scroll.verticalScrollBar()
    bar.setValue(scroll_value % max(1, bar.maximum()))
    # Imitate the recording producer that exposed the live defect. This grab is
    # a trigger, never evidence: it can render a new pose while native pixels
    # still contain an old pose underneath opaque scroll-area descendants.
    host.grab()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
    before_image, before = native_pixels(host)

    # Capture evidence BEFORE repairing the window. An independently repainted
    # native reference allows comparison of all controls at this exact scroll
    # position; it also resets the next movement sample's initial backing store.
    mask = actor.mask()
    actor.clearMask()
    host.repaint()
    scroll.viewport().repaint()
    actor.viewport().repaint()
    qtbot.wait(35)
    reference_image, reference = native_pixels(host)
    difference = np.max(np.abs(before[:, :, :3].astype(np.int16)
                               - reference[:, :, :3].astype(np.int16)), axis=2)
    changed = difference > 3
    count = int(changed.sum())
    if count:
        before_image.save(str(tmp_path / f"{label}-before.png"))
        reference_image.save(str(tmp_path / f"{label}-reference.png"))
    actor.setMask(mask)
    qtbot.wait(5)
    assert count == 0, (
        f"{label}: {count} stale/clipped native pixels; "
        f"before/reference evidence in {tmp_path}"
    )


def test_fast_boost_erases_old_parts_over_nested_scroll_controls(nested_surface, qtbot, tmp_path):
    _, _, actor = nested_surface
    goals = [QPointF(790, 230), QPointF(220, 530), QPointF(760, 450), QPointF(150, 250)]
    for journey, goal in enumerate(goals):
        assert actor.relocate_to(goal, seconds=.3, style="boost")
        for step in range(8):
            # Several scene mutations before posted paint events match the
            # recording tick's repeated character-frame composition.
            for _ in range(3):
                actor.advance_frame(.04 / 3)
            assert_current_native_buffer(
                nested_surface, qtbot, tmp_path, f"boost-{journey}-{step}",
                journey*179 + step*83,
            )
        assert not actor.relocation.active
    assert actor.robot.boost_level == 0


def test_depth_motion_erases_old_scaled_parts_over_nested_scroll_controls(nested_surface, qtbot, tmp_path):
    _, _, actor = nested_surface
    assert actor.approach_viewer(hold=.2, scale=2.5)
    original = QPointF(actor.robot.pos())
    maximum_scale = actor.robot.scale()
    maximum_distance = 0.
    for step in range(20):
        for _ in range(3):
            actor.advance_frame(.08)
        maximum_scale = max(maximum_scale, actor.robot.scale())
        delta = actor.robot.pos() - original
        maximum_distance = max(maximum_distance, abs(delta.x()) + abs(delta.y()))
        assert_current_native_buffer(
            nested_surface, qtbot, tmp_path, f"depth-{step}", step*67,
        )
    assert maximum_scale > actor.character_scale*2
    assert maximum_distance > 100
    assert not actor.presentation.busy
    assert actor.robot.scale() == pytest.approx(actor.character_scale)


@pytest.mark.parametrize("source_kind", ("button", "row"))
def test_carried_zoom_erases_entire_path_before_deferred_paint(
        nested_surface, qtbot, tmp_path, source_kind):
    from screph_character.presentation.zoom import ElementZoom
    host, scroll, actor = nested_surface
    source = scroll.widget().findChildren(QPushButton)[0]
    if source_kind == "row":
        source = source.parentWidget()
    zoom = ElementZoom(host, actor)
    try:
        assert zoom.start(source, scale=2.5, seconds=1.4, hold_seconds=.3)
        phases = set()
        maximum_scale = 1.
        for step in range(55):
            for _ in range(3):
                actor.advance_frame(.04)
                phases.add(zoom.state)
                maximum_scale = max(maximum_scale, zoom.current_scale)
            assert_current_native_buffer(
                nested_surface, qtbot, tmp_path, f"carry-{source_kind}-{step}", 0)
            if not zoom.busy:
                break
        assert {"approach", "grip", "lift", "forward", "hold", "back", "idle"} <= phases
        assert maximum_scale == pytest.approx(2.5)
        assert not zoom.busy
        assert actor.robot.scale() == pytest.approx(actor.character_scale)
    finally:
        zoom.close()


def test_carried_zoom_does_not_accumulate_ghosts_between_phase_changes(
        nested_surface, qtbot, tmp_path):
    from screph_character.presentation.zoom import ElementZoom
    host, scroll, actor = nested_surface
    source = scroll.widget().findChildren(QPushButton)[0].parentWidget()
    zoom = ElementZoom(host, actor)
    try:
        assert zoom.start(source, scale=1.5, seconds=.6, hold_seconds=1.6)
        phase = zoom.state
        sampled = set()
        for step in range(110):
            for _ in range(3):
                actor.advance_frame(.04 / 3)
            host.grab()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
            # Keep the normal native buffer across all frames of each phase.
            # No reference repaint may erase an accumulated trail mid-flight.
            if zoom.state != phase:
                sampled.add(phase)
                assert_current_native_buffer(
                    nested_surface, qtbot, tmp_path, f"carry-accumulated-{phase}", 0)
                phase = zoom.state
            if not zoom.busy:
                break
        assert {"approach", "grip", "lift", "forward", "hold", "back"} <= sampled
        assert not zoom.busy
    finally:
        zoom.close()


def test_work_overlap_keeps_flying_rig_and_carried_item_visible(nested_surface, qtbot, tmp_path):
    from screph_character.presentation.zoom import ElementZoom
    _, _, actor = nested_surface
    assert actor.relocate_to(QPointF(650, 300), seconds=.5, style="boost")
    actor.advance_frame(.1)
    assert_current_native_buffer(nested_surface, qtbot, tmp_path, "work-visible-boost", 0)
    _, before = native_pixels(nested_surface[0])
    rect = actor.robot.sceneBoundingRect()
    actor.work_area.protect("active-control", lambda: (QRectF(rect),))
    assert actor.work_area.overlapping and actor.robot.effectiveOpacity() == 1
    assert_current_native_buffer(nested_surface, qtbot, tmp_path, "work-overlap-boost", 0)
    _, after = native_pixels(nested_surface[0])
    assert np.array_equal(before, after)  # Installing protection must not erase the flying rig.
    actor.work_area.clear()
    assert_current_native_buffer(nested_surface, qtbot, tmp_path, "work-restored-boost", 0)
    source = actor.world.root.findChildren(QPushButton)[0]
    zoom = ElementZoom(actor.world.root, actor)
    assert zoom.start(source, interactive=True)
    actor.advance_frame(1.8)
    rect = actor.robot.sceneBoundingRect()
    actor.work_area.protect("other-active-control", lambda: (QRectF(rect),))
    assert actor.work_area.overlapping and actor.robot.effectiveOpacity() == 1 and zoom.item.effectiveOpacity() > 0
    assert_current_native_buffer(nested_surface, qtbot, tmp_path, "work-visible-carry", 0)
    zoom.close()
    actor.work_area.clear()
    assert_current_native_buffer(nested_surface, qtbot, tmp_path, "work-released", 0)
