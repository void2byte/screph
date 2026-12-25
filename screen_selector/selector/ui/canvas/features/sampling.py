from __future__ import annotations
import logging

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor

from screen_selector.selector.application.pixel_sampler import PixelSampler
from screen_selector.selector.domain.feature_geometry import target_offset
from screen_selector.selector.domain.feature_sampling import (
    color_payload,
    summarize_grid,
    summarize_region,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)

logger = logging.getLogger(__name__)


class FeatureSampling:
    def __init__(self, context):
        self.context = context

    def sample_pixel(self, position: QPointF) -> tuple[FeaturePoint, dict] | None:
        probe = PixelSampler().sample(
            self.context.canvas_controller.image_source, position
        )
        if probe.x is None or probe.y is None or probe.rgba is None:
            return None
        return FeaturePoint(probe.x, probe.y), color_payload(QColor(*probe.rgba))

    def _refresh_feature_sampling(self, feature: ImagePrimitiveFeature) -> None:
        if feature.kind in {
            FeatureKind.PIXEL,
            FeatureKind.PATTERN,
            FeatureKind.REGION_GRID,
            FeatureKind.STATIC_DIFF,
        } and (not self.context._has_source_image()):
            logger.warning(
                "FeatureController: sampling refresh skipped for %s because source image is missing",
                getattr(feature, "id", ""),
            )
            return
        if feature.point is not None:
            sample = self.sample_pixel(QPointF(feature.point.x, feature.point.y))
            feature.color = sample[1] if sample is not None else {}
        if feature.geometry is not None:
            feature.summary = summarize_region(
                self.context._canonical_pixmap(), feature.geometry
            )
            if feature.kind == FeatureKind.REGION_GRID:
                current = dict(feature.grid or {})
                feature.grid = summarize_grid(
                    self.context._canonical_pixmap(),
                    feature.geometry,
                    rows=int(current.get("rows", 3) or 3),
                    cols=int(current.get("cols", 3) or 3),
                )
            if feature.target_point is not None:
                feature.target_offset = target_offset(
                    feature.geometry, feature.target_point
                )
