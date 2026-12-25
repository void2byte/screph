"""Qt point conversions at the Canvas widget boundary."""

from __future__ import annotations
from typing import Any, Mapping
from PySide6.QtCore import QPointF
from screen_selector.selector.domain.image_coordinates import CanvasImageContext


class ImageCoordinateMapper:
    """Mapper for widget, canvas and persisted image coordinate spaces."""

    def __init__(
        self,
        context: CanvasImageContext | Mapping[str, Any] | None = None,
        *,
        scale_factor: float = 1.0,
    ) -> None:
        if isinstance(context, CanvasImageContext):
            self.context = context
        else:
            self.context = CanvasImageContext.from_capture_context(context)
        try:
            scale = float(scale_factor)
        except (TypeError, ValueError):
            scale = 1.0
        self.scale_factor = scale if scale > 0 else 1.0

    def widget_to_canvas(self, point: QPointF) -> QPointF:
        if self.scale_factor == 0:
            return QPointF(point)
        return QPointF(point.x() / self.scale_factor, point.y() / self.scale_factor)

    def canvas_to_widget(self, point: QPointF) -> QPointF:
        return QPointF(point.x() * self.scale_factor, point.y() * self.scale_factor)

    def transform_xy(
        self,
        x: int,
        y: int,
        *,
        source_space: str,
        target_space: str,
    ) -> tuple[int, int]:
        return self.context.transform_xy(
            x,
            y,
            source_space=source_space,
            target_space=target_space,
        )

    def transform_bbox(
        self,
        bbox: Mapping[str, Any],
        *,
        source_space: str = "screenshot_raw_px",
        target_space: str,
    ) -> dict[str, int]:
        return self.context.transform_bbox(
            bbox,
            source_space=source_space,
            target_space=target_space,
        )
