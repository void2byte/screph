"""Relation strokes, decorations and picking keep logical screen dimensions."""

import numpy as np
import pytest
from types import SimpleNamespace
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView
from screen_selector.selector.ui.styling.selection_style_settings import SelectionStyleSettings
from test_canvas_select_drag import scene


@pytest.mark.parametrize("scale,ratio", [(1.0, 1.0), (2.0, 1.5)])
def test_large_relation_layer_cache_tracks_geometry_style_and_zoom(qtbot, scale, ratio):
    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(101)]
    paths = {edge.id: [QPointF(20, 20 + index % 9), QPointF(70, 40 + index % 9)]
             for index, edge in enumerate(edges)}
    renderer = EdgeRendererView()
    viewport = QRectF(10, 5, 190, 150)
    def painted(cached):
        image = QImage(int(220*ratio), int(180*ratio), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.setClipRect(viewport)
            painter.scale(scale, scale)
            renderer.draw_edges(painter, edges, {}, {}, paths, scale,
                                viewport_rect=viewport if cached else None)
        finally:
            painter.end()
        return np.frombuffer(image.constBits(), dtype=np.uint8).copy()
    expected = painted(False)
    actual = painted(True)
    np.testing.assert_allclose(actual, expected, atol=1)
    np.testing.assert_array_equal(painted(True), actual)
    paths["0"][1].setX(95)  # Even an in-place geometry change invalidates the bitmap.
    renderer.set_style(SelectionStyleSettings(edge_width=3, edge_color="#ff00ff"))
    actual = painted(True)
    expected = painted(False)
    np.testing.assert_allclose(actual, expected, atol=1)
    assert len(renderer._last_drawn_edges) == 101


def _color_bounds(image, color, *, left=0, right=None):
    pixels = np.frombuffer(image.constBits(), dtype=np.uint32).reshape(image.height(), image.width())
    matches = np.argwhere(pixels[:, left:right] == QColor(color).rgba())
    assert matches.size
    y0, x0 = matches.min(axis=0)
    y1, x1 = matches.max(axis=0)
    return int(x1 - x0 + 1), int(y1 - y0 + 1)


@pytest.mark.parametrize("edge_type", [EdgeType.HIERARCHY, EdgeType.ASSOCIATION])
@pytest.mark.parametrize("cached_path", [False, True])
@pytest.mark.parametrize("fixed_frames", [False, True])
@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_relation_render_and_hit_targets_keep_screen_size(
    qtbot, tmp_path, edge_type, cached_path, fixed_frames, scale,
):
    renderer = EdgeRendererView()
    renderer.set_style(SelectionStyleSettings(
        fixed_thickness=fixed_frames, edge_width=2, edge_min_length=0,
    ))
    edge = Edge(
        id="relation", source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
        edge_type=edge_type,
    )
    points = [QPointF(40 / scale, 64 / scale), QPointF(280 / scale, 64 / scale)]
    # Keep anchors at the same screen positions to measure rendered sizes.
    elements = {
        "a": SimpleNamespace(x1=40 / scale, y1=64 / scale, width=12 / scale, height=12 / scale),
        "b": SimpleNamespace(x1=278 / scale, y1=62 / scale, width=12 / scale, height=12 / scale),
    }
    image = QImage(320, 128, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(scale, scale)
    renderer.draw_edges(
        painter, [edge], elements, {},
        edge_paths={edge.id: points} if cached_path else None,
        scale_factor=scale,
    )
    painter.end()

    width, height = _color_bounds(image, "blue")
    assert 9 <= width <= 11
    assert 9 <= height <= 11
    width, height = _color_bounds(image, "#808080")
    assert 9 <= width <= 11
    assert 9 <= height <= 11
    if edge_type == EdgeType.ASSOCIATION:
        width, height = _color_bounds(image, "green")
        assert 9 <= width <= 11
        assert 9 <= height <= 11

    body_color = "#8A8A8A" if edge_type == EdgeType.HIERARCHY else "#2ECC71"
    assert _color_bounds(image, body_color, left=80, right=120)[1] <= 2
    arrow = renderer._create_arrowhead(points[0], points[1], scale)
    assert QLineF(arrow[0], arrow[1]).length() * scale == pytest.approx(10)
    assert QLineF(arrow[0], arrow[2]).length() * scale == pytest.approx(10)

    for marker in renderer._last_drawn_markers:
        center = marker["pos"]
        assert renderer.get_marker_at_pos(center + QPointF(0, 6 / scale), scale_factor=scale) is marker
        assert renderer.get_marker_at_pos(center + QPointF(0, 8 / scale), scale_factor=scale) is None
    assert image.save(str(tmp_path / "relation.png"))


@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_hover_and_pending_relation_preserve_screen_sizes(qtbot, scale):
    renderer = EdgeRendererView()
    renderer.set_style(SelectionStyleSettings(fixed_thickness=False, edge_width=2))
    renderer.set_hovered_edge("edge")
    renderer.set_hovered_mid_edge("edge")
    edge = Edge(id="edge", source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"))
    points = [QPointF(40 / scale, 64 / scale), QPointF(280 / scale, 64 / scale)]
    image = QImage(320, 128, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(scale, scale)
    renderer.draw_edges(painter, [edge], {}, {}, edge_paths={edge.id: points}, scale_factor=scale)
    painter.end()
    assert _color_bounds(image, "#00FF00", left=80, right=120)[1] <= 4
    width, height = _color_bounds(image, "#FFA500")
    assert 15 <= width <= 17
    assert 15 <= height <= 17

    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(scale, scale)
    renderer.draw_phantom_edge(painter, *points, scale_factor=scale)
    painter.end()
    assert _color_bounds(image, "red", left=80, right=120)[1] <= 2
    assert _color_bounds(image, "red", left=260)[1] <= 12


def test_edge_picking_width_uses_current_zoom_even_with_scaling_frame_contours(scene):
    canvas, view, _frame, _feature, _history = scene
    view.edge_renderer.set_style(SelectionStyleSettings(fixed_thickness=False))
    for scale in (0.05, 1, 5.16, 64):
        view.set_scale_factor(scale)
        assert canvas._get_edge_hit_width_canvas() * scale == pytest.approx(3)


def test_marker_hit_test_uses_current_zoom_before_next_paint(qtbot):
    renderer = EdgeRendererView()
    image = QImage(320, 128, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    edge = Edge(id="edge", source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"))
    renderer.draw_edges(
        painter, [edge], {}, {},
        edge_paths={edge.id: [QPointF(40, 64), QPointF(280, 64)]}, scale_factor=1,
    )
    painter.end()
    midpoint = QPointF(160, 64)
    assert renderer.get_marker_at_pos(midpoint + QPointF(0, 6), scale_factor=1)["type"] == "mid"
    assert renderer.get_marker_at_pos(midpoint + QPointF(0, 6), scale_factor=5.16) is None
    assert renderer.get_marker_at_pos(midpoint + QPointF(0, 6 / 5.16), scale_factor=5.16)["type"] == "mid"


def test_small_relation_layer_is_reused_between_paints_of_an_unchanged_frame(qtbot, monkeypatch):
    """A frame with a few dozen relations used to rebuild every path on every paint."""
    minimum = EdgeRendererView.LAYER_CACHE_MIN_EDGES
    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(minimum)]
    paths = {edge.id: [QPointF(20, 20 + index * 9), QPointF(70, 40 + index * 9)]
             for index, edge in enumerate(edges)}
    renderer = EdgeRendererView()
    builds = []
    original = renderer._draw_edges_uncached
    monkeypatch.setattr(renderer, "_draw_edges_uncached",
                        lambda *args, **kwargs: (builds.append(1), original(*args, **kwargs))[1])
    viewport = QRectF(0, 0, 200, 160)

    def painted(count=minimum, cached=True):
        image = QImage(220, 180, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            renderer.draw_edges(painter, edges[:count], {}, {}, paths, 1.0,
                                viewport_rect=viewport if cached else None)
        finally:
            painter.end()
        return np.frombuffer(image.constBits(), dtype=np.uint8).copy()

    first = painted()
    assert builds == [1]
    np.testing.assert_array_equal(painted(), first)
    np.testing.assert_array_equal(painted(), first)
    assert builds == [1]  # composited from the layer, not rebuilt
    np.testing.assert_allclose(painted(cached=False), first, atol=1)

    builds.clear()
    paths["0"][1].setX(95)
    painted()
    assert builds == [1]  # geometry changed: one rebuild

    builds.clear()
    painted(count=minimum - 1)
    painted(count=minimum - 1)
    assert builds == [1, 1]  # too few relations to keep a pane-sized bitmap
    assert renderer._layer_cache is None
