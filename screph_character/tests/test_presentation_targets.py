"""Prove snapshot geometry, sharp rendering and read-only source lifetime."""

import math

import pytest
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication, QGraphicsOpacityEffect, QGraphicsScene, QGraphicsView,
    QLineEdit, QScrollArea, QWidget,
)
from shiboken6 import delete

from screph_character.presentation.targets import WidgetTarget


class PaintedSource(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#c82d31"))
        painter.fillRect(0, 0, 12, 12, QColor("#32a4cf"))


def surface(qtbot):
    host = QWidget()
    host.resize(500, 360)
    qtbot.addWidget(host)
    view = QGraphicsView(host)
    view.setGeometry(host.rect())
    view.setScene(QGraphicsScene(view))
    view.setSceneRect(0, 0, 500, 360)
    source = PaintedSource(host)
    source.setGeometry(50, 60, 100, 40)
    host.show()
    qtbot.waitExposed(host)
    return host, view, source


def test_render_is_sharp_at_requested_dpr_and_has_actual_source_pixels(qtbot):
    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view)
    assert target.valid()
    pixmap = target.capture(3.0)
    dpr = view.devicePixelRatioF() * 3
    assert pixmap.devicePixelRatioF() == dpr
    assert pixmap.width() == math.ceil(source.width() * dpr)
    assert pixmap.height() == math.ceil(source.height() * dpr)
    assert abs(pixmap.deviceIndependentSize().width() - source.width()) < 1 / dpr
    image = pixmap.toImage()
    assert image.pixelColor(round(4 * dpr), round(4 * dpr)) == QColor("#32a4cf")
    assert image.pixelColor(round(30 * dpr), round(20 * dpr)) == QColor("#c82d31")
    source.setDisabled(True)
    assert target.valid()  # Decorative disabled controls are still presentable.


def test_geometry_refreshes_after_move_resize_and_scene_transform(qtbot):
    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view)
    initial = target.scene_rect()
    source.move(source.pos() + QPoint(17, 9))
    source.resize(140, 70)
    current = target.scene_rect()
    assert current.x() == pytest.approx(initial.x() + 17)
    assert current.y() == pytest.approx(initial.y() + 9)
    assert current.width() == pytest.approx(140)
    assert current.height() == pytest.approx(70)
    view.scale(2, 2)
    assert target.scene_rect().width() == pytest.approx(70)
    assert target.scene_rect().height() == pytest.approx(35)
    assert target.capture().deviceIndependentSize().width() == pytest.approx(140)


def test_scroll_mapping_tracks_visible_source_and_rejects_partial_crop(qtbot):
    host, view, unused_source = surface(qtbot)
    area = QScrollArea(host)
    area.setGeometry(20, 20, 220, 200)
    content = QWidget()
    content.resize(200, 600)
    source = PaintedSource(content)
    source.setGeometry(25, 100, 80, 30)
    area.setWidget(content)
    area.show()
    target = WidgetTarget(source, view)
    assert target.valid()
    initial = target.scene_rect()
    area.verticalScrollBar().setValue(40)
    assert target.valid()
    assert target.scene_rect().y() == pytest.approx(initial.y() - 40)
    area.verticalScrollBar().setValue(110)
    assert not target.valid()
    with pytest.raises(ValueError):
        target.capture()


def test_hidden_destroyed_foreign_and_overlay_sources_are_rejected(qtbot):
    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view)
    source.hide()
    assert not target.valid()
    with pytest.raises(ValueError):
        target.scene_rect()
    source.show()
    delete(source)
    assert not target.valid()
    with pytest.raises(ValueError):
        target.capture()
    foreign = QWidget()
    qtbot.addWidget(foreign)
    foreign.show()
    assert not WidgetTarget(foreign, view).valid()
    assert not WidgetTarget(view, view).valid()
    assert not WidgetTarget(host, view).valid()
    assert not WidgetTarget(view.viewport(), view).valid()
    delete(view)
    assert not target.valid()


def test_native_and_window_container_sources_are_rejected(qtbot):
    host, view, source = surface(qtbot)
    source.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    target = WidgetTarget(source, view)
    assert not target.valid()
    with pytest.raises(ValueError, match="non-native"):
        target.capture()
    from PySide6.QtGui import QWindow

    container = QWidget.createWindowContainer(QWindow(), host)
    container.setGeometry(10, 10, 100, 40)
    container.show()
    assert not WidgetTarget(container, view).valid()


def test_capture_preserves_input_value_focus_parent_and_graphics_effect(qtbot):
    host, view, unused_source = surface(qtbot)
    source = QLineEdit("original", host)
    source.setGeometry(20, 160, 180, 35)
    effect = QGraphicsOpacityEffect(source)
    effect.setOpacity(0.8)
    effect.setEnabled(False)
    source.setGraphicsEffect(effect)
    source.show()
    host.activateWindow()
    source.setFocus()
    qtbot.waitUntil(lambda: source.hasFocus())
    changes = []
    source.textChanged.connect(changes.append)
    before_focus = QApplication.focusWidget()
    target = WidgetTarget(source, view)
    image = target.capture()
    assert not image.isNull()
    rendered = image.toImage()
    assert any(rendered.pixelColor(x, y).alpha() for x in range(0, rendered.width(), 10) for y in range(0, rendered.height(), 10))
    assert source.text() == "original" and changes == []
    assert QApplication.focusWidget() is before_focus
    assert source.parentWidget() is host and source.graphicsEffect() is effect
    assert source.isVisible() and source.isEnabled()
    effect.setEnabled(True)
    assert not target.valid()
    with pytest.raises(ValueError, match="graphics effects"):
        target.capture()
    assert source.graphicsEffect() is effect and effect.isEnabled()
    assert source.text() == "original" and QApplication.focusWidget() is before_focus


@pytest.mark.parametrize("scale", [0, -1, float("inf"), float("nan")])
def test_invalid_resolution_rejected(qtbot, scale):
    host, view, source = surface(qtbot)
    with pytest.raises(ValueError, match="scale"):
        WidgetTarget(source, view).capture(scale)


@pytest.mark.parametrize("change,reason", [("hide", "unavailable"), ("reparent", "unavailable"), ("delete", "destroyed")])
def test_binding_invalidates_immediately_once_and_never_revives(qtbot, change, reason):
    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view)
    notifications = []
    target.invalidated.connect(notifications.append)
    assert target.snapshot().available
    if change == "hide":
        source.hide()
        assert notifications == [reason]
        source.show()
    elif change == "reparent":
        container = QWidget(host)
        container.setGeometry(host.rect())
        container.show()
        source.setParent(container)
        assert notifications == [reason]
        source.show()
    else:
        delete(source)
        assert target.widget is None
    assert notifications == [reason]
    assert not target.valid() and not target.snapshot().available
    target.close()
    assert notifications == [reason]


def test_ancestor_hide_and_reparent_invalidate_without_an_animation_frame(qtbot):
    host, view, unused_source = surface(qtbot)
    container = QWidget(host)
    container.setGeometry(20, 20, 200, 100)
    source = PaintedSource(container)
    source.setGeometry(10, 10, 80, 30)
    container.show()
    source.show()
    target = WidgetTarget(source, view)
    notifications = []
    target.invalidated.connect(notifications.append)
    assert target.valid()
    container.hide()
    assert notifications == ["unavailable"]
    container.show()
    assert not target.valid()
    target.close()
    fresh = WidgetTarget(source, view)
    fresh.invalidated.connect(notifications.append)
    container.setParent(None)
    assert notifications == ["unavailable", "unavailable"]
    container.setParent(host)
    fresh.close()


def test_snapshot_anchor_uses_copied_scene_geometry_and_stable_identity(qtbot):
    from PySide6.QtCore import QPointF
    host, view, source = surface(qtbot)
    view.scale(2, 2)
    calls = []

    def anchor(rect):
        calls.append(QRectF(rect))
        point = QPointF(rect.right()-3, rect.center().y())
        rect.setWidth(0)  # The consumer cannot mutate the snapshot's bounds.
        return point

    target = WidgetTarget(source, view, anchor=anchor)
    initial = target.snapshot()
    assert initial.available and initial.rect.width() == pytest.approx(50)
    assert initial.point.x() == pytest.approx(initial.rect.right()-3)
    source.move(source.pos()+QPoint(20, 10))
    current = target.snapshot()
    assert current.identity == initial.identity
    assert current.point.x()-initial.point.x() == pytest.approx(10)
    assert current.point.y()-initial.point.y() == pytest.approx(5)
    assert len(calls) == 2 and initial.rect.width() == pytest.approx(50)
    target.close()


def test_point_target_allows_effects_but_capture_retains_safety(qtbot):
    host, view, source = surface(qtbot)
    effect = QGraphicsOpacityEffect(source)
    source.setGraphicsEffect(effect)
    target = WidgetTarget(source, view, capture_required=False)
    assert target.snapshot().available
    assert not WidgetTarget(source, view).valid()
    with pytest.raises(ValueError, match="graphics effects"):
        target.capture()
    target.close()


def test_close_detaches_and_deleted_source_is_not_retained(qtbot):
    import gc
    import weakref
    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view)
    notifications = []
    target.invalidated.connect(notifications.append)
    reference = weakref.ref(source)
    target.close()
    source.hide()
    delete(source)
    del source
    gc.collect()
    assert reference() is None
    assert target.widget is None and not target.snapshot().available
    assert notifications == []


def test_frame_context_reuses_common_ancestors_and_next_frame_refreshes(qtbot):
    from screph_character.presentation.visibility import TargetVisibility

    class CountedContainer(QWidget):
        mappings = 0

        def mapToGlobal(self, *args):
            self.mappings += 1
            return super().mapToGlobal(*args)

    host, view, unused = surface(qtbot)
    parent = host
    ancestors = []
    for _ in range(8):
        parent = CountedContainer(parent)
        parent.setGeometry(1, 1, 300, 240)
        parent.show()
        ancestors.append(parent)
    sources = []
    for x in (15, 100, 185):
        source = PaintedSource(parent)
        source.setGeometry(x, 30, 60, 25)
        source.show()
        sources.append(source)
    targets = [WidgetTarget(source, view, capture_required=False) for source in sources]
    for ancestor in ancestors:
        ancestor.mappings = 0
    context = TargetVisibility()
    initial = [target.snapshot(visibility=context) for target in targets]
    assert all(snapshot.available for snapshot in initial)
    assert all(ancestor.mappings == 1 for ancestor in ancestors)
    ancestors[0].move(11, 16)
    context = TargetVisibility()
    current = [target.snapshot(visibility=context) for target in targets]
    assert all(ancestor.mappings == 2 for ancestor in ancestors)
    assert all(after.rect.topLeft() - before.rect.topLeft() == QPoint(10, 15)
               for before, after in zip(initial, current))


def test_region_callback_rechecks_a_cached_ancestor_mask(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QRegion
    from screph_character.presentation.visibility import TargetVisibility

    host, view, source = surface(qtbot)
    target = WidgetTarget(source, view, capture_required=False)
    context = TargetVisibility()
    assert target.snapshot(visibility=context).available
    calls = []

    def region():
        calls.append(True)
        host.setMask(QRegion(QRect(0, 0, 20, 20)))
        return source.rect()

    target.region = region
    assert not target.snapshot(visibility=context).available
    assert len(calls) == 1
    host.clearMask()


def test_anchor_callback_cannot_leave_stale_visibility_for_next_target(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QRegion
    from screph_character.presentation.visibility import TargetVisibility

    host, view, source = surface(qtbot)
    other = PaintedSource(host)
    other.setGeometry(200, 60, 100, 40)
    other.show()
    target = WidgetTarget(source, view, capture_required=False)
    neighbour = WidgetTarget(other, view, capture_required=False)
    context = TargetVisibility()
    assert neighbour.snapshot(visibility=context).available

    def anchor(rect):
        other.setMask(QRegion(QRect(0, 0, 10, 10)))
        return rect.center()

    target.anchor = anchor
    assert target.snapshot(visibility=context).available
    assert not neighbour.snapshot(visibility=context).available


@pytest.mark.parametrize("mutation", ["mask", "move", "hide", "delete"])
def test_anchor_callback_revalidates_its_own_snapshot_without_a_second_call(qtbot, mutation):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QRegion

    host, view, source = surface(qtbot)
    calls = []

    def anchor(rect):
        calls.append(True)
        if mutation == "mask":
            source.setMask(QRegion(QRect(0, 0, 10, 10)))
        elif mutation == "move":
            source.move(source.pos() + QPoint(10, 0))
        elif mutation == "hide":
            source.hide()
        else:
            delete(source)
        return rect.center()

    target = WidgetTarget(source, view, anchor=anchor, capture_required=False)
    assert not target.snapshot().available
    assert len(calls) == 1
