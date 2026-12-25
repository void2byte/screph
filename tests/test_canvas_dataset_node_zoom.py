"""Logical dataset cards share a snapshot, but keep each pane's screen size."""

from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_FORMAT, DATASET_MODEL_RELATION_FORMAT,
)
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.ui.canvas.dataset_nodes import (
    dataset_nodes_for_scale, draw_dataset_node, project_dataset_nodes,
)
from screen_selector.selector.ui.canvas.rendering.edge_layout import EdgeLayoutEngine
from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView
from screen_selector.selector.ui.canvas.widgets.tooltip_presenter import CanvasTooltipPresenter


def _scene(*, anchored=False):
    frame = ScreenElement(10, 20, 50, 60, id="frame")
    binding = {
        "format": DATASET_BINDING_FORMAT, "dataset_id": "dataset-a",
        "task_ref": "detection.axis_aligned_boxes.v1", "name": "Buttons",
    }
    if anchored:
        frame.properties["learning_dataset"] = binding
    edge = Edge(
        EdgeEndpoint.element("frame"), EdgeEndpoint.dataset_model("dataset-a"),
        id="model-edge", edge_type=EdgeType.DATASET_MODEL,
        properties={"dataset_model": {
            "format": DATASET_MODEL_RELATION_FORMAT,
            "model_selection": "active_for_dataset", "endpoints": {"target": binding},
        }},
    )
    return frame, edge


@pytest.mark.parametrize("scale", [0.05, 0.25, 1.0, 5.16, 64.0])
@pytest.mark.parametrize("ratio", [1.0, 1.5, 2.0])
def test_shared_card_projection_render_and_hit_remain_screen_sized(qtbot, tmp_path, scale, ratio):
    frame, edge = _scene()
    original = deepcopy(frame.__dict__)
    shared = project_dataset_nodes([edge], {frame.id: frame}, {}, scale=0.37)
    node = shared["dataset:dataset-a"]
    local = dataset_nodes_for_scale(shared, scale=scale)
    card = local[node.id]
    assert card.width * scale == pytest.approx(168)
    assert card.height * scale == pytest.approx(34)
    assert (card.x1 - frame.x2) * scale == pytest.approx(24)
    assert (card.y1 - frame.y1) * scale == pytest.approx(12)
    assert local[frame.id] is frame
    assert shared[node.id] is node and node.scale == 0.37
    assert dataset_nodes_for_scale(local, scale=scale) is local

    renderer = ElementRendererView()
    def render(zoom):
        image = QImage(int(240 * ratio), int(100 * ratio), QImage.Format.Format_ARGB32)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            # Keep the image anchor at a fixed screen position for raster QA.
            painter.translate(16 - frame.x2 * zoom, 16 - frame.y1 * zoom)
            painter.scale(zoom, zoom)
            transform = painter.worldTransform()
            renderer.draw_elements(painter, {node.id: node}, scale_factor=zoom)
            assert painter.worldTransform() == transform
        finally:
            painter.end()
        return image

    reference = render(1.0)
    actual = render(scale)
    expected_pixels = np.frombuffer(reference.constBits(), dtype=np.uint8)
    actual_pixels = np.frombuffer(actual.constBits(), dtype=np.uint8)
    # Small fractional transform noise is allowed; typography must not resize.
    assert np.count_nonzero(expected_pixels != actual_pixels) < actual_pixels.size * 0.01
    pixels = actual_pixels.reshape(actual.height(), actual.width(), 4)
    ys, xs = np.nonzero(pixels[:, :, 3])
    assert (xs.max() - xs.min() + 1) / ratio == pytest.approx(170, abs=2)
    assert (ys.max() - ys.min() + 1) / ratio == pytest.approx(36, abs=2)
    assert actual.save(str(tmp_path / "dataset-card.png"))
    assert renderer.dataset_node_at(QPointF(card.x1 + 1 / scale, card.y1 + 1 / scale)) == edge.id
    assert renderer.dataset_node_at(QPointF(card.x2 + 2 / scale, card.y1)) == ""
    # A zoom can precede the queued paint; hit testing uses the current scale.
    next_scale = 0.05 if scale == 64 else 64.0
    next_card = dataset_nodes_for_scale(shared, scale=next_scale)[node.id]
    assert renderer.dataset_node_at(
        QPointF(next_card.x2 - 1 / next_scale, next_card.y2 - 1 / next_scale),
        scale_factor=next_scale,
    ) == edge.id
    assert frame.__dict__ == original


@pytest.mark.parametrize("scale", [0.05, 5.16, 64.0])
def test_dataset_relation_reprojects_shared_paths_for_current_pane(qtbot, scale):
    frame, edge = _scene()
    shared = project_dataset_nodes([edge], {frame.id: frame}, {}, scale=1)
    renderer = EdgeRendererView()
    cached = EdgeLayoutEngine().compute([edge], shared, {}, renderer.style, 1).edge_paths
    image = QImage(400, 200, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        renderer.draw_edges(painter, [edge], shared, {}, cached, scale)
        first = renderer._layout_engine._last_result
        renderer.draw_edges(painter, [edge], shared, {}, cached, scale)
        assert renderer._layout_engine._last_result is first
        assert renderer._layout_engine.last_compute_cache_hit
    finally:
        painter.end()
    card = dataset_nodes_for_scale(shared, scale=scale)["dataset:dataset-a"]
    endpoint = renderer._last_drawn_edges[0]["segments"][-1][-1]
    assert endpoint.x() == pytest.approx(card.x1 + card.width / 6)
    assert endpoint.y() == pytest.approx(card.y1 + card.height / 6)
    assert shared[card.id].scale == 1


def test_anchored_dataset_keeps_image_geometry_and_has_no_card(qtbot):
    frame, edge = _scene(anchored=True)
    shared = project_dataset_nodes([edge], {frame.id: frame}, {}, scale=0.05)
    node = shared["dataset:dataset-a"]
    assert node.properties["canvas_dataset_anchor"]
    assert (node.x1, node.y1, node.x2, node.y2) == (10, 20, 50, 60)
    assert dataset_nodes_for_scale(shared, scale=64) is shared
    image = QImage(100, 100, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        draw_dataset_node(painter, node, scale=64)
    finally:
        painter.end()
    assert not np.any(np.frombuffer(image.constBits(), dtype=np.uint8))


@pytest.mark.parametrize("scale", [0.05, 64.0])
def test_dataset_tooltip_uses_current_card_bounds_without_domain_geometry(qtbot, scale):
    frame, edge = _scene()
    shared = project_dataset_nodes([edge], {frame.id: frame}, {}, scale=1)
    card = dataset_nodes_for_scale(shared, scale=scale)["dataset:dataset-a"]
    view = SimpleNamespace(
        _layer_visible=lambda _layer: True, scale_factor=scale,
        elements_to_draw=shared, element_renderer=ElementRendererView(),
        map_widget_to_canvas=lambda pos: pos / scale, authoring_annotations={},
    )
    presenter = CanvasTooltipPresenter()
    point = QPointF(card.x2 - 1 / scale, card.y2 - 1 / scale) * scale
    assert presenter._authoring_tooltip_at(view, point) == "Buttons"
    # Ordinary geometry remains usable with logical cards in the shared map.
    assert presenter._authoring_tooltip_at(view, QPointF(11, 21) * scale) == "frame"


def test_pane_dataset_layout_does_not_write_canonical_bend_properties(qtbot):
    frame, edge = _scene()
    second = deepcopy(edge)
    second.id = "second-model-edge"
    second.properties["bend_sign"] = -1
    edges = [edge, second]
    before = [deepcopy(item.properties) for item in edges]
    shared = project_dataset_nodes(edges, {frame.id: frame}, {}, scale=1)
    renderer = EdgeRendererView()
    image = QImage(400, 200, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        for scale in (0.05, 1.0, 5.16, 64.0):
            painter.resetTransform()
            painter.scale(scale, scale)
            renderer.draw_edges(painter, edges, shared, {}, scale_factor=scale)
            assert [item.properties for item in edges] == before
            segments = renderer._last_drawn_edges[1]["segments"]
            assert len(segments) > 1
    finally:
        painter.end()
