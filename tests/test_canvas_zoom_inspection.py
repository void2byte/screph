"""Screen-sized resize targets and current-pointer inspection during viewport changes."""

from types import SimpleNamespace
import gc
import weakref

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.image_inspection_controller import ImageInspectionController
from screen_selector.selector.domain.canvas_render_snapshot import BorrowedCanvasRenderView
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames.handles import (
    resize_handle_at_point, resize_handle_rects,
)
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.image_inspection.magnifier_view import MagnifierView
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from screen_selector.shared.enums import ResizeHandleType
from test_canvas_frame_picking import _mark_dataset
from test_canvas_select_drag import scene


@pytest.mark.parametrize("kind", ["element", "dataset", "feature"])
@pytest.mark.parametrize("scale", [0.05, 0.5, 1.0, 5.16, 16.0, 64.0])
def test_resize_handle_size_and_hit_target_use_screen_pixels(scene, kind, scale):
    canvas, view, frame, feature, _history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    owner, item = (
        (canvas.feature_controller, feature)
        if kind == "feature" else (canvas.element_controller, frame)
    )
    view.set_scale_factor(scale)
    rect = owner.get_resize_handles_rects(item.id)[ResizeHandleType.MIDDLE_LEFT]
    assert rect.width() * scale == pytest.approx(9.0)
    assert rect.height() * scale == pytest.approx(9.0)
    center = rect.center()
    assert resize_handle_at_point(owner, item, center - QPointF(8 / scale, 0)) is not None
    assert resize_handle_at_point(owner, item, center - QPointF(10 / scale, 0)) is None


@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_polygon_vertex_handles_preserve_configured_screen_size(scale):
    owner = SimpleNamespace(
        view=SimpleNamespace(scale_factor=scale),
        _get_handle_size=lambda: 12,
        active_vertex_index=1,
    )
    item = SimpleNamespace(geometry_v1=GeometryV1(
        kind="polygon", points=((100, 100), (400, 100), (400, 400)),
    ))
    handles = resize_handle_rects(owner, item)
    assert handles[("vertex", 0)].width() * scale == pytest.approx(12)
    assert handles[("vertex_active", 1)].width() * scale == pytest.approx(18)
    assert resize_handle_at_point(owner, item, QPointF(100 - 8 / scale, 100)) == ("vertex", 0)
    assert resize_handle_at_point(owner, item, QPointF(100 - 10 / scale, 100)) is None


def test_published_handle_sizes_survive_zoom_without_scene_rebuild(scene, qtbot, tmp_path):
    canvas, view, frame, _feature, _history = scene
    view.set_scale_factor(0.5)
    canvas.set_mode("resize")
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    canvas.update_view()
    revision = canvas._render_revision
    assert view.resize_handles_scale == 0.5
    handles = {ResizeHandleType.TOP_LEFT: view.resize_handles_to_draw[ResizeHandleType.TOP_LEFT]}
    snapshot = BorrowedCanvasRenderView(
        source_revision=0, context_revision=0, render_revision=1,
        resize_handles_data=handles, resize_handles_scale=view.resize_handles_scale,
    )
    secondary = CanvasWidgetView()
    qtbot.addWidget(secondary)
    secondary.update_render_data(**snapshot.render_kwargs())
    center = handles[ResizeHandleType.TOP_LEFT].center()
    for target_view in (view, secondary):
        for scale in (0.05, 1, 5.16, 64):
            target_view.set_scale_factor(scale)
            target = QImage(128, 128, QImage.Format.Format_ARGB32)
            target.fill(Qt.GlobalColor.transparent)
            painter = QPainter(target)
            painter.translate(64, 64)
            painter.scale(scale, scale)
            painter.translate(-center.x(), -center.y())
            target_view.element_renderer.draw_resize_handles(
                painter, handles, scale_factor=target_view.scale_factor,
                handles_scale=target_view.resize_handles_scale,
            )
            painter.end()
            occupied = [
                (x, y) for y in range(128) for x in range(128)
                if target.pixelColor(x, y).alpha()
            ]
            xs, ys = zip(*occupied)
            assert max(xs) - min(xs) + 1 == 10  # 9 px square + 1 px outline
            assert max(ys) - min(ys) + 1 == 10
            assert target.pixelColor(64, 64) == QColor("white")
            assert target.save(str(tmp_path / f"handle-{id(target_view)}-{scale}.png"))
    assert canvas._render_revision == revision


@pytest.fixture
def inspection_viewport(qtbot, monkeypatch):
    image = QImage(512, 384, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    painter = QPainter(image)
    painter.fillRect(0, 0, 256, 192, QColor("red"))
    painter.end()
    source = CanvasImageSource.from_qimage(image, source_ref="zoom-regression.png")
    view = CanvasWidgetView()
    view.apply_source_projection(source, source.context, source_revision=1, context_revision=1)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidget(view)
    scroll.resize(240, 180)
    scroll.show()
    QApplication.processEvents()
    inspector = ImageInspectionController(
        canvas_view=view, canvas_controller=SimpleNamespace(image_source=source), parent=scroll,
    )
    loupe = MagnifierView()
    qtbot.addWidget(loupe)
    loupe.resize(252, 252)
    loupe.set_grid_enabled(False)
    loupe.set_crosshair_enabled(False)
    inspector.inspection_source_changed.connect(loupe.set_source)
    inspector.live_probe_changed.connect(loupe.set_probe)
    view.view_state_changed.connect(lambda state: loupe.set_canvas_scale(state["scale"]))
    pointer = [scroll.viewport().mapToGlobal(QPoint(80, 60))]
    monkeypatch.setattr(QCursor, "pos", lambda: QPoint(pointer[0]))
    inspector.handle_canvas_mouse_move(SimpleNamespace(
        position=lambda: QPointF(view.mapFromGlobal(pointer[0])),
    ))
    return view, scroll, inspector, loupe, pointer


def _assert_current_pixel(view, inspector, loupe, pointer, qtbot):
    expected = view.map_widget_to_canvas(QPointF(view.mapFromGlobal(pointer[0])))
    qtbot.waitUntil(lambda: (
        inspector.live_probe.image_x == pytest.approx(expected.x())
        and inspector.live_probe.image_y == pytest.approx(expected.y())
    ))
    assert loupe._probe is inspector.live_probe
    layout = loupe._resolve_layout(loupe._probe)
    assert layout.source_left + layout.columns // 2 == inspector.live_probe.x
    assert layout.source_top + layout.rows // 2 == inspector.live_probe.y


def test_zoom_and_pan_resample_current_cursor_without_mouse_move(inspection_viewport, qtbot):
    view, scroll, inspector, loupe, pointer = inspection_viewport
    zoom = ZoomManager()
    previous = inspector.live_probe
    for scale, cursor in ((5.16, QPoint(130, 90)), (2, QPoint(100, 75)), (0.75, QPoint(90, 70))):
        # Move the sampled native pointer without delivering mouseMoveEvent,
        # as can happen while wheel events resize and scroll the canvas.
        pointer[0] = scroll.viewport().mapToGlobal(cursor)
        zoom.apply_zoom_with_anchor(
            view, scroll, scale, QPointF(view.mapFromGlobal(pointer[0])),
        )
        _assert_current_pixel(view, inspector, loupe, pointer, qtbot)
        assert inspector.live_probe != previous
        previous = inspector.live_probe
        assert loupe.effective_zoom_factor() == pytest.approx(scale * 4)
    scroll.horizontalScrollBar().setValue(70)
    scroll.verticalScrollBar().setValue(45)
    _assert_current_pixel(view, inspector, loupe, pointer, qtbot)
    assert inspector.live_probe != previous


def test_zoom_away_from_cursor_and_viewport_exit_clear_only_live_probe(inspection_viewport, qtbot):
    view, scroll, inspector, loupe, pointer = inspection_viewport
    inspector._publish_pending_stable_probe()
    stable = inspector.current_probe
    ZoomManager().apply_zoom_with_anchor(view, scroll, 4, QPointF(160, 120))
    _assert_current_pixel(view, inspector, loupe, pointer, qtbot)
    assert inspector.live_probe != stable
    assert inspector.current_probe is stable
    pointer[0] = scroll.mapToGlobal(QPoint(-20, -20))
    view.set_scale_factor(3)
    qtbot.waitUntil(lambda: not inspector.live_probe.inside_image)
    assert not loupe._probe.inside_image
    assert inspector.current_probe is stable
    assert not inspector._stable_hover_timer.isActive()


def test_inspection_rebind_disconnects_old_view_and_preserves_same_view_hover(inspection_viewport, qtbot):
    view, scroll, inspector, loupe, pointer = inspection_viewport
    pending = inspector._pending_stable_probe
    inspector.bind_canvas_view(view)
    assert inspector._pending_stable_probe is pending
    assert inspector._stable_hover_timer.isActive()
    secondary = CanvasWidgetView(scroll)
    inspector.bind_canvas_view(secondary, "secondary")
    qtbot.waitUntil(lambda: not inspector._viewport_probe_timer.isActive())
    view.set_scale_factor(5)
    assert not inspector._viewport_probe_timer.isActive()
    assert inspector.live_probe.pane_id == "secondary"
    assert not inspector.live_probe.inside_image
    secondary.deleteLater()
    qtbot.waitUntil(lambda: inspector._canvas_view is None)
    assert not inspector._viewport_probe_timer.isActive()


def test_inspection_view_and_controller_can_be_garbage_collected(qtbot):
    view = CanvasWidgetView()
    inspector = ImageInspectionController(
        canvas_view=view, canvas_controller=SimpleNamespace(image_source=None),
    )
    view_ref = weakref.ref(view)
    controller_ref = weakref.ref(inspector)
    del view, inspector
    gc.collect()
    QApplication.processEvents()
    assert view_ref() is None
    assert controller_ref() is None
