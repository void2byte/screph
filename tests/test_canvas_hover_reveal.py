"""Hover reveals original image pixels through every nested frame fill."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QMainWindow, QScrollArea

from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.settings_schema import iter_screen_selector_specs
from settings_core import SettingsScope
from settings_modules.settings_manager import SettingsManager
from settings_modules.selector_settings_dialog import SelectorSettingsDialog
from test_canvas_frame_picking import _mark_dataset


@pytest.fixture
def canvas(qtbot):
    image = QImage(360, 240, QImage.Format.Format_RGB32)
    image.fill(QColor(240, 195, 125))
    painter = QPainter(image)
    for x in range(0, image.width(), 20):
        painter.fillRect(x, 0, 10, image.height(), QColor(70, 130, 205))
    painter.end()
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.set_image_source(CanvasImageSource.from_qimage(image, source_ref="hover.png"))
    view.set_pixel_grid_enabled(False)
    frames = [
        ScreenElement(20, 20, 220, 210, id="outer"),
        ScreenElement(70, 70, 190, 180, id="inner"),
        ScreenElement(180, 120, 330, 230, id="overlap"),
    ]
    feature = ImagePrimitiveFeature(
        id="feature", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox={"x": 100, "y": 100, "w": 50, "h": 50}),
    )
    view.update_render_data(elements={f.id: f for f in frames}, features={feature.id: feature})
    return view, image, frames, feature


def _hover(view, x, y):
    point = view.map_canvas_to_widget(QPointF(x, y))
    view.set_cursor_guides_global_point(QPointF(view.mapToGlobal(point.toPoint())))


def _render(view, image):
    result = image.copy()
    painter = QPainter(result)
    try:
        path = view.frame_fill_reveal_path()
        for layer in ("annotations", "features"):
            view._paint_pipeline.draw_layer(
                view, painter, layer, has_base_pixmap=True,
                highlighted_ids=set(), reveal_path=path,
            )
    finally:
        painter.end()
    return result


@pytest.mark.parametrize("frame_kind", ["element", "selection_area", "dataset"])
def test_nested_fills_reveal_original_pixels_and_preserve_unhovered_content(canvas, frame_kind, tmp_path):
    view, image, frames, _feature = canvas
    if frame_kind == "selection_area":
        mark_as_selection_area(frames[0])
    elif frame_kind == "dataset":
        _mark_dataset(frames[0])
    view.selected_element_id = "inner"
    before = _render(view, image)
    for x, y in ((40, 160), (90, 140), (120, 130), (200, 160)):
        assert before.pixel(x, y) != image.pixel(x, y)

    _hover(view, 40, 160)
    after = _render(view, image)
    for x, y in ((40, 160), (90, 140), (120, 130), (200, 160)):
        assert after.pixel(x, y) == image.pixel(x, y)
    assert after.pixel(280, 170) == before.pixel(280, 170) != image.pixel(280, 170)
    assert after.pixel(70, 140) == before.pixel(70, 140) != image.pixel(70, 140)
    assert view.selected_element_id == "inner"

    # Entering the inner frame keeps the enclosing frame and all of its contents clear.
    _hover(view, 90, 140)
    assert _render(view, image) == after
    QApplication.sendEvent(view, QEvent(QEvent.Type.Leave))
    assert _render(view, image) == before
    before.save(str(tmp_path / "dimmed.png"))
    after.save(str(tmp_path / "revealed.png"))


@pytest.mark.parametrize("shape", [GeometryKind.ELLIPSE, GeometryKind.POLYGON, GeometryKind.POLYLINE])
def test_hover_uses_closed_shape_not_bounding_box(canvas, shape):
    view, image, frames, _feature = canvas
    frame = frames[0]
    frame.geometry_v1 = (
        GeometryV1(shape, box=frame.geometry_v1.bounds) if shape == GeometryKind.ELLIPSE
        else GeometryV1(shape, points=((20, 20), (220, 20), (20, 210)))
    )
    view.update_render_data(elements={frame.id: frame}, features={})
    _hover(view, 215, 205)
    assert view.frame_fill_reveal_path().isEmpty()
    _hover(view, 80, 80)
    if shape == GeometryKind.POLYLINE:
        assert view.frame_fill_reveal_path().isEmpty()
    else:
        assert _render(view, image).pixel(80, 90) == image.pixel(80, 90)


def test_nested_feature_fills_and_feature_hover_share_reveal_mask(canvas):
    view, image, frames, feature = canvas
    # A larger feature frame also reveals nested element fills without changing ownership.
    feature.geometry = FeatureGeometry(type="rect", bbox={"x": 10, "y": 10, "w": 330, "h": 225})
    _hover(view, 15, 160)
    result = _render(view, image)
    assert result.pixel(90, 140) == image.pixel(90, 140)
    assert result.pixel(280, 170) == image.pixel(280, 170)
    _hover(view, 350, 235)
    assert _render(view, image).pixel(90, 140) != image.pixel(90, 140)


def test_zoom_pan_and_second_pane_keep_hover_in_view_coordinates(canvas, qtbot):
    view, image, frames, _feature = canvas
    other = CanvasWidgetView()
    qtbot.addWidget(other)
    other.update_render_data(elements=view.elements_to_draw, features=view.features_to_draw)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidget(view)
    scroll.resize(180, 150)
    scroll.show()
    QApplication.processEvents()
    _hover(view, 40, 50)
    assert view.frame_fill_reveal_path().contains(QPointF(120, 130))
    assert other.frame_fill_reveal_path().isEmpty()
    assert other.selection_style().reveal_on_hover

    # No mouse move: the same screen point now lies before the outer frame.
    view.set_scale_factor(5.16)
    assert view.frame_fill_reveal_path().isEmpty()
    # Scrolling the frame under that point must repaint it, even inside Qt's blit area.
    scroll.horizontalScrollBar().setValue(150)
    scroll.verticalScrollBar().setValue(150)
    QApplication.processEvents()
    assert view._frame_fill_reveal_path.contains(QPointF(120, 130))
    scroll.takeWidget()
    view.setParent(None)


def test_widget_paint_and_wheel_use_latest_pointer_without_mouse_move(canvas, tmp_path):
    view, image, _frames, _feature = canvas
    view.show()
    QApplication.processEvents()
    _hover(view, 350, 235)
    dimmed = view.grab().toImage()
    assert dimmed.pixel(120, 130) != image.pixel(120, 130)
    _hover(view, 40, 160)
    revealed = view.grab().toImage()
    assert revealed.pixel(120, 130) == image.pixel(120, 130)
    dimmed.save(str(tmp_path / "canvas-dimmed.png"))
    revealed.save(str(tmp_path / "canvas-revealed.png"))

    _hover(view, 350, 235)
    view.mouse_wheel_signal.connect(lambda event: view.set_scale_factor(2))
    position = QPointF(100, 150)
    event = QWheelEvent(
        position, QPointF(view.mapToGlobal(position.toPoint())), QPoint(), QPoint(0, 120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    view.wheelEvent(event)
    assert view.scale_factor == 2
    assert view.frame_fill_reveal_path().contains(QPointF(120, 130))


def test_checkbox_persists_and_applies_to_all_panes_without_restart(canvas, qtbot, tmp_path, monkeypatch):
    view, image, _frames, _feature = canvas
    specs = {spec.key: spec for spec in iter_screen_selector_specs()}
    spec = specs["selection.style.reveal_on_hover"]
    assert spec.default is True and spec.value_type is bool and spec.scope == SettingsScope.USER
    manager = SettingsManager(str(tmp_path / "settings.json"))
    window = QMainWindow()
    qtbot.addWidget(window)
    window.canvas_view = view
    second = CanvasWidgetView(window)
    window.canvas_workspace = SimpleNamespace(panes=lambda: [SimpleNamespace(canvas_view=view), SimpleNamespace(canvas_view=second)])
    for name in ("_create_ui_tab", "_create_semantic_selection_tab", "_create_ai_agent_tab", "_create_files_tab"):
        monkeypatch.setattr(SelectorSettingsDialog, name, lambda self: None)
    dialog = SelectorSettingsDialog(manager)
    qtbot.addWidget(dialog)
    tab = dialog.settings_tabs[0]
    _hover(view, 40, 160)
    assert _render(view, image).pixel(120, 130) == image.pixel(120, 130)
    checkbox = tab.reveal_on_hover_checkbox
    assert checkbox.isChecked() and checkbox.text()
    checkbox.setChecked(False)
    assert view.selection_style().reveal_on_hover  # Draft only until Apply.
    assert dialog.apply_settings()
    assert manager.get_setting("selection.style.reveal_on_hover") is False
    assert not view.selection_style().reveal_on_hover
    assert not second.selection_style().reveal_on_hover
    assert _render(view, image).pixel(120, 130) != image.pixel(120, 130)
    checkbox.setChecked(True)
    assert dialog.apply_settings()
    assert _render(view, image).pixel(120, 130) == image.pixel(120, 130)
