"""Canvas annotations retain UI dimensions, including fractional display DPI."""

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from screen_selector.selector.domain.features import FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView
from screen_selector.selector.ui.canvas.rendering.feature_renderer_view import FeatureRendererView
from screen_selector.selector.ui.canvas.rendering.screen_space import screen_space


def _render(draw, scale, ratio):
    image = QImage(int(480 * ratio), int(200 * ratio), QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.translate(60, 80)
        painter.scale(scale, scale)
        draw(painter, scale)
    finally:
        painter.end()
    return np.frombuffer(image.constBits(), dtype=np.uint32).reshape(
        image.height(), image.width(),
    ).copy()


@pytest.mark.parametrize("ratio", [1.0, 1.5])
@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
@pytest.mark.parametrize("decoration", ["pixel", "target", "status", "semantics", "match"])
def test_feature_decorations_keep_screen_raster(qapp, ratio, scale, decoration):
    renderer = FeatureRendererView()
    feature = ImagePrimitiveFeature(
        id="pixel", kind=FeatureKind.PIXEL,
        point=FeaturePoint(0, 0), color={"hex": "#123456"},
    )

    def draw(painter, zoom):
        if decoration == "target":
            renderer._draw_target(painter, 0, 0)
        elif decoration == "match":
            renderer._draw_match_target(painter, 0, 0, QColor("#ffaa11"))
        else:
            renderer.draw_features(
                painter, {feature.id: feature},
                selected_feature_id=feature.id if decoration == "semantics" else None,
                feature_statuses={feature.id: {"feature_issue_status": "error"}}
                if decoration == "status" else None,
                feature_semantics={feature.id: {
                    "feature_kind_badge": "PIX", "display_id": "12",
                    "feature_owner_label": "8", "feature_relation_count": 2,
                }} if decoration == "semantics" else None,
                scale_factor=zoom,
            )

    expected = _render(draw, 1.0, ratio)
    assert np.any(expected)
    np.testing.assert_array_equal(_render(draw, scale, ratio), expected)


@pytest.mark.parametrize("ratio", [1.0, 1.5])
@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_element_id_keeps_font_and_padding(qapp, ratio, scale):
    renderer = ElementRendererView()
    element = ScreenElement(0, 0, 100, 60, id="a", display_id="123")

    def draw(painter, zoom):
        renderer.draw_elements(painter, {element.id: element}, scale_factor=zoom)

    # Only the white annotation is compared: frame geometry still scales.
    expected = _render(draw, 1.0, ratio) == QColor("white").rgba()
    actual = _render(draw, scale, ratio) == QColor("white").rgba()
    assert np.any(expected)
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("ratio", [1.0, 1.5])
@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_roi_caption_matches_its_screen_hit_box(qapp, ratio, scale):
    renderer = ElementRendererView()

    def draw(painter, zoom):
        element = SimpleNamespace(x1=0, y1=0, width=40 / zoom, height=40 / zoom)
        source_box = renderer.cv_badge_rect(element, scale_factor=zoom)
        mapped = painter.worldTransform().mapRect(source_box)
        assert mapped.width() == pytest.approx(12)
        assert mapped.height() == pytest.approx(7.5)
        renderer._draw_cv_badge(painter, element, scale_factor=zoom)

    expected = _render(draw, 1.0, ratio)
    assert np.any(expected)
    np.testing.assert_array_equal(_render(draw, scale, ratio), expected)


@pytest.mark.parametrize("ratio", [1.0, 1.5])
@pytest.mark.parametrize("scale", [0.05, 1.0, 5.16, 64.0])
def test_cv_label_keeps_font_below_the_region(qapp, ratio, scale):
    renderer = ElementRendererView()
    element = ScreenElement(0, 0, 100, 60, id="a")

    def draw(painter, zoom):
        # Hold the bottom-left anchor on screen while zooming the true region.
        painter.translate(0, -element.height)
        renderer.draw_elements(
            painter, {element.id: element}, scale_factor=zoom,
            authoring_annotations={element.id: {"cv_label": "Detect"}},
        )

    expected = _render(draw, 1.0, ratio) == renderer.highlight_color.rgba()
    actual = _render(draw, scale, ratio) == renderer.highlight_color.rgba()
    assert np.any(expected)
    np.testing.assert_array_equal(actual, expected)


def test_screen_space_restores_painter_state_and_preserves_device_ratio(qapp):
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(1.5)
    painter = QPainter(image)
    try:
        painter.translate(14, 20)
        painter.scale(5.16, 5.16)
        painter.setClipRect(QRectF(1, 2, 10, 12))
        painter.setPen(QPen(QColor("red"), 2))
        transform, clip, pen = painter.worldTransform(), painter.clipPath(), painter.pen()
        with pytest.raises(ValueError), screen_space(painter) as original:
            assert original == transform
            assert painter.worldTransform().isIdentity()
            assert painter.deviceTransform().m11() == pytest.approx(1.5)
            assert original.map(QPointF(0, 0)) == QPointF(14, 20)
            painter.setPen(QColor("blue"))
            raise ValueError("restore even when drawing fails")
        assert painter.worldTransform() == transform
        assert painter.clipPath() == clip
        assert painter.pen() == pen
    finally:
        painter.end()
