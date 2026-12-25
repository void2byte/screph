"""Read-only projection of explicitly declared payload geometry onto its preview."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen


@dataclass(frozen=True)
class InspectionGeometry:
    image: QImage | None
    bbox: tuple[float, float, float, float] | None
    coordinate_space: str
    source_identity: dict[str, Any]
    reason: str = ""


def resolve_inspection_geometry(preview: dict, geometry: dict) -> InspectionGeometry:
    """Never infer bbox format, source, transform or coordinates from displayed text."""
    image = preview.get("qimg")
    space = str(geometry.get("coordinate_space") or "")
    source = geometry.get("source_identity")
    source = dict(source) if isinstance(source, dict) else {}

    def unavailable(reason: str) -> InspectionGeometry:
        return InspectionGeometry(None, None, space, source, reason)

    if not isinstance(image, QImage) or image.isNull():
        return unavailable("missing_preview")
    if not space or not str(preview.get("coordinate_space") or ""):
        return unavailable("undeclared_coordinate_space")
    if space not in {"input_image_px", "working_image_px", "processing_image_px", "source_image_px",
                     "base_image_px", "frame_px", "roi_px", "image_px"}:
        return unavailable("unsupported_coordinate_space")
    if space != preview["coordinate_space"]:
        return unavailable("coordinate_space_mismatch")
    if not source or not isinstance(preview.get("source_identity"), dict) or not preview["source_identity"]:
        return unavailable("missing_source")
    if source != preview["source_identity"]:
        return unavailable("source_mismatch")
    spatial = geometry.get("spatial")
    if not isinstance(spatial, dict) or not spatial or not isinstance(preview.get("spatial"), dict) or not preview["spatial"]:
        return unavailable("missing_spatial")
    if spatial != preview["spatial"]:
        return unavailable("spatial_mismatch")
    size = preview.get("image_size")
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in size)):
        return unavailable("preview_size_mismatch")
    raw = geometry.get("bbox")
    if not isinstance(raw, (list, tuple)) or len(raw) != 4 or any(isinstance(v, bool) for v in raw):
        return unavailable("invalid_bbox")
    try:
        x1, y1, a, b = (float(v) for v in raw)
    except (TypeError, ValueError, OverflowError):
        return unavailable("invalid_bbox")
    fmt = str(geometry.get("bbox_format") or "")
    if fmt == "xyxy":
        x2, y2 = a, b
    elif fmt == "xywh":
        x2, y2 = x1 + a, y1 + b
    else:
        return unavailable("unsupported_bbox_format")
    bbox = (x1, y1, x2, y2)
    if not all(math.isfinite(v) for v in bbox) or x2 <= x1 or y2 <= y1:
        return unavailable("invalid_bbox")
    if x1 < 0 or y1 < 0 or x2 > size[0] or y2 > size[1]:
        return unavailable("outside_preview")
    sx, sy = image.width() / size[0], image.height() / size[1]
    return InspectionGeometry(image, (x1 * sx, y1 * sy, x2 * sx, y2 * sy), space, source)


def draw_inspection_geometry(resolved: InspectionGeometry, color: QColor) -> QImage | None:
    if resolved.image is None or resolved.bbox is None:
        return None
    result = resolved.image.copy()
    painter = QPainter(result)
    painter.setPen(QPen(color, 2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    x1, y1, x2, y2 = resolved.bbox
    painter.drawRect(QRectF(x1, y1, x2 - x1, y2 - y1))
    painter.end()
    return result
