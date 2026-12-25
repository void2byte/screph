"""Canvas aid decoration dimensions and hit regions are logical screen units."""

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from screen_selector.selector.domain.features import FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames import constraints, picking
from screen_selector.selector.ui.canvas.rendering.paint_pipeline import CanvasPaintPipeline
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import CanvasViewAidDrawContext, CanvasViewAidRegistry


SCALES = (0.05, 1.0, 5.16, 64.0)


def _payload(name, scale):
    region = {"x": 40 / scale, "y": 60 / scale, "width": 150 / scale, "height": 50 / scale}
    if name == "component_evidence":
        return {"regions": [dict(region, selected=True, evidence_id="E42", centroid=(100 / scale, 80 / scale))]}
    if name == "temporal_cv":
        return {"regions": [dict(region, label="Track 42", confidence=0.9)], "badges": [{"label": "event", "state": "ready"}],
                "vectors": [{"x": 45 / scale, "y": 130 / scale, "dx": 100 / scale, "dy": 0}]}
    if name == "object_marquee":
        return {"enabled": True, "rect": (40 / scale, 60 / scale, 190 / scale, 110 / scale),
                "count": 3, "element_count": 2, "feature_count": 1}
    if name == "region_draft":
        return {"type": "polygon", "points": [(40 / scale, 60 / scale), (190 / scale, 110 / scale)],
                "anchors": [(40 / scale, 60 / scale)]}
    if name == "agent_preview":
        return {"cells": [{"x1": 40 / scale, "y1": 60 / scale, "x2": 190 / scale, "y2": 110 / scale}]}
    return (QPointF(40 / scale, 60 / scale), QPointF(190 / scale, 60 / scale))


def _paint_aid(name, scale, ratio):
    image = QImage(round(280 * ratio), round(160 * ratio), QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        registry = CanvasViewAidRegistry()
        registry.apply(name, _payload(name, scale))
        registry.draw_names((name,), painter, context=CanvasViewAidDrawContext(scale_factor=scale))
    finally:
        painter.end()
    return image


def _alpha_geometry(image):
    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
    alpha = pixels[:, :, 3]
    points = np.argwhere(alpha > 50)
    assert len(points)
    extent = points.max(axis=0) - points.min(axis=0)
    return extent, np.count_nonzero(alpha > 50)


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("ratio", (1.0, 1.5))
@pytest.mark.parametrize("name", ("component_evidence", "temporal_cv", "object_marquee", "region_draft", "agent_preview", "active_segment_line"))
def test_aid_text_strokes_and_markers_keep_screen_dimensions(qapp, name, scale, ratio):
    expected_extent, expected_ink = _alpha_geometry(_paint_aid(name, 1.0, ratio))
    extent, ink = _alpha_geometry(_paint_aid(name, scale, ratio))
    np.testing.assert_allclose(extent, expected_extent, atol=2)
    assert ink == pytest.approx(expected_ink, rel=0.08, abs=5)


def _controller(items, scale):
    def visible_frames(*, candidate_filter, **_kwargs):
        return SimpleNamespace(elements={}, features={key: item for key, item in items.items() if candidate_filter(item)})
    return SimpleNamespace(
        view=SimpleNamespace(scale_factor=scale, canvas_layer_states=("features",), layer_visible=lambda _: True),
        visible_elements_map=lambda: {}, visible_features_map=lambda: items,
        visible_frame_maps=visible_frames, elements_cache={}, features_cache=items,
    )


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("anchor_field", ("point", "target_point"))
def test_point_hit_radius_matches_eight_screen_pixels_in_both_picking_paths(monkeypatch, scale, anchor_field):
    monkeypatch.setattr(picking, "geometry_settings_for_controller", lambda _: SimpleNamespace(get_path_hit_width=lambda: 4))
    feature = ImagePrimitiveFeature(id="point", kind=FeatureKind.PIXEL, **{anchor_field: FeaturePoint(100, 100)})
    controller = _controller({feature.id: feature}, scale)
    for distance, hit in ((7.9, True), (8.1, False)):
        point = QPointF(100 + distance / scale, 100)
        assert bool(picking.frames_at_point(controller, "feature", point)) is hit
        assert bool(picking.subjects_at_point(controller, point, objects_only=True)) is hit


@pytest.mark.parametrize("scale", SCALES)
def test_path_hit_width_stays_in_screen_pixels(monkeypatch, scale):
    monkeypatch.setattr(picking, "geometry_settings_for_controller", lambda _: SimpleNamespace(get_path_hit_width=lambda: 4))
    path = ScreenElement(100, 0, 100, 200, id="path")
    path.geometry_v1 = GeometryV1(GeometryKind.POLYLINE, points=((100, 0), (100, 200)))
    controller = _controller({path.id: path}, scale)
    assert picking.frames_at_point(controller, "feature", QPointF(100 + 1.9 / scale, 100))
    assert not picking.frames_at_point(controller, "feature", QPointF(100 + 2.1 / scale, 100))


@pytest.mark.parametrize("scale", SCALES)
def test_snap_tolerance_is_six_screen_pixels(monkeypatch, scale):
    monkeypatch.setattr(constraints, "snap_axes", lambda *_: ([100], [100]))
    controller = SimpleNamespace(view=SimpleNamespace(scale_factor=scale), frame_action_state=SimpleNamespace(snap=True))
    assert constraints.snap_point(controller, QPointF(100 + 5.9 / scale, 100)) == QPointF(100, 100)
    outside = QPointF(100 + 6.1 / scale, 100)
    assert constraints.snap_point(controller, outside) == outside


@pytest.mark.parametrize("scale", SCALES)
def test_linked_cursor_screen_size(qapp, scale):
    def draw(zoom):
        image = QImage(100, 100, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.scale(zoom, zoom)
            view = SimpleNamespace(
                _layer_visible=lambda _: False, resize_handles_layer="annotations",
                _linked_cursor_canvas_point=QPointF(50 / zoom, 50 / zoom), scale_factor=zoom,
            )
            CanvasPaintPipeline().draw_view_aids(view, painter, None, has_base_pixmap=True)
        finally:
            painter.end()
        return _alpha_geometry(image)
    expected, expected_ink = draw(1)
    actual, ink = draw(scale)
    np.testing.assert_allclose(actual, expected, atol=1)
    assert ink == pytest.approx(expected_ink, abs=3)


@pytest.mark.parametrize("scale", SCALES)
def test_overlap_cycle_proximity_is_three_screen_pixels(scale):
    candidates = (SelectionSubject.element("a"), SelectionSubject.element("b"))
    controller = SimpleNamespace(view=SimpleNamespace(scale_factor=scale))
    assert picking.choose_at_point(controller, QPointF(100, 100), candidates=candidates) == candidates[0]
    assert picking.choose_at_point(controller, QPointF(100 + 2.9 / scale, 100), candidates=candidates, cycle=True) == candidates[1]
    assert picking.choose_at_point(controller, QPointF(100 + 6.1 / scale, 100), candidates=candidates, cycle=True) == candidates[0]


@pytest.mark.parametrize("scale", SCALES)
def test_feature_geometry_hit_path_uses_current_zoom(monkeypatch, scale):
    from screen_selector.selector.ui.canvas.features import controller as feature_module

    monkeypatch.setattr(feature_module, "geometry_settings_for_controller", lambda _: SimpleNamespace(get_path_hit_width=lambda: 4))
    controller = SimpleNamespace(context=SimpleNamespace(view=SimpleNamespace(scale_factor=scale), canvas_controller=None))
    geometry = SimpleNamespace(geometry_v1=GeometryV1(GeometryKind.POLYLINE, points=((100, 0), (100, 200))))
    contains = feature_module.FeatureController._geometry_contains_point
    assert contains(controller, geometry, QPointF(100 + 1.9 / scale, 100))
    assert not contains(controller, geometry, QPointF(100 + 2.1 / scale, 100))
