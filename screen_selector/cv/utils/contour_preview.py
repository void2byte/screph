from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from PySide6.QtGui import QImage


_CONTOUR_COLOR_BGR = (0, 184, 255)
_DARK_BACKGROUND_BGR = (18, 22, 28)
_MAX_FALLBACK_SIDE = 1600
_MAX_MEASUREMENT_ROWS = 200
CONTOUR_MEASUREMENTS_FORMAT = "screph.cv.contour-measurements.v1"


def _contour_items(contours: Any) -> list[Any]:
    if contours is None:
        return []
    try:
        return [contours] if isinstance(contours, np.ndarray) else list(contours)
    except (TypeError, ValueError):
        return [contours]


def _points(contour: Any) -> np.ndarray | None:
    try:
        array = np.asarray(contour)
        if not ((array.ndim == 2 and array.shape[1] == 2)
                or (array.ndim == 3 and array.shape[1:] == (1, 2))):
            return None
        if array.dtype.kind not in "iuf" or not array.size:
            return None
        # OpenCV measurements accept float32 contours. Keep fractional pixels;
        # integer rounding belongs only to drawing, never to measurement.
        with np.errstate(over="ignore", invalid="ignore"):
            points = np.ascontiguousarray(array, dtype=np.float32).reshape(-1, 1, 2)
        if not np.isfinite(points).all() or np.max(np.abs(points.astype(np.float64))) > 2**30:
            return None
        return points
    except (TypeError, ValueError, OverflowError):
        return None


def build_contour_measurements(contours: Any) -> dict[str, Any]:
    """Bounded display measurements in original stage pixels, not thumbnails.

    IDs preserve the original payload order, including gaps for invalid entries.
    This is a presentation projection, not an additional CV numeric output.
    """
    items = _contour_items(contours)
    rows = []
    invalid_count = 0
    for index, contour in enumerate(items, start=1):
        points = _points(contour)
        if points is None:
            invalid_count += 1
            continue
        if len(rows) >= _MAX_MEASUREMENT_ROWS:
            continue
        area = float(cv2.contourArea(points))
        perimeter = float(cv2.arcLength(points, True))
        rows.append({"id": index, "area_px2": area, "perimeter_px": perimeter,
                     "circularity": 4.0 * np.pi * area / (perimeter * perimeter) if perimeter else None})
    return {"format": CONTOUR_MEASUREMENTS_FORMAT, "coordinate_space": "stage_px",
            "title": "Contours", "columns": ["id", "area_px2", "perimeter_px", "circularity"],
            "total_rows": len(items), "total_count": len(items), "shown_count": len(rows),
            "invalid_count": invalid_count, "truncated": len(items) - invalid_count > len(rows),
            "rows": rows}


def _reference_canvas(reference_image: Any) -> np.ndarray | None:
    if not isinstance(reference_image, np.ndarray) or reference_image.size == 0:
        return None
    image = np.asarray(reference_image)
    try:
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.ndim == 3 and image.shape[2] == 4:
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        elif image.ndim == 3 and image.shape[2] == 3:
            image = image.copy()
        else:
            return None
    except cv2.error:
        return None
    if image.dtype != np.uint8:
        image = np.nan_to_num(image)
        if np.issubdtype(image.dtype, np.floating) and image.size:
            try:
                if float(np.max(image)) <= 1.0 and float(np.min(image)) >= 0.0:
                    image = image * 255.0
            except (TypeError, ValueError):
                return None
        image = np.clip(image, 0, 255).astype(np.uint8)
    # A dimmed source keeps the contour readable over both light and dark pixels.
    return cv2.convertScaleAbs(image, alpha=0.48, beta=0)


def _dark_fallback_canvas(
    contours: list[np.ndarray],
) -> tuple[np.ndarray, list[np.ndarray]] | tuple[None, list[np.ndarray]]:
    points = np.concatenate([item.reshape(-1, 2) for item in contours], axis=0)
    if points.size == 0:
        return None, contours
    min_xy = points.min(axis=0).astype(np.float64)
    max_xy = points.max(axis=0).astype(np.float64)
    extent = np.maximum(max_xy - min_xy, 1.0)
    padding = 12.0
    scale = min(
        1.0,
        (_MAX_FALLBACK_SIDE - padding * 2.0) / max(float(extent.max()), 1.0),
    )
    width = max(32, int(round(float(extent[0]) * scale + padding * 2.0 + 1.0)))
    height = max(32, int(round(float(extent[1]) * scale + padding * 2.0 + 1.0)))
    transformed = [
        np.rint((item.astype(np.float64) - min_xy) * scale + padding)
        .astype(np.int32)
        .reshape(-1, 1, 2)
        for item in contours
    ]
    canvas = np.full((height, width, 3), _DARK_BACKGROUND_BGR, dtype=np.uint8)
    return canvas, transformed


def _bgr_to_qimage(image: np.ndarray) -> QImage | None:
    try:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    except cv2.error:
        return None
    height, width = rgb.shape[:2]
    return QImage(
        rgb.data,
        int(width),
        int(height),
        int(rgb.strides[0]),
        QImage.Format.Format_RGB888,
    ).copy()


def build_contours_preview_qimage(
    contours: Any,
    *,
    reference_image: Any = None,
) -> QImage | None:
    """Render contour geometry without publishing a synthetic mask payload.

    The preferred view overlays a high-contrast outline on a dimmed source image.
    When no source image is available, a tightly fitted dark canvas is used.
    """

    indexed = [(index, points) for index, contour in enumerate(_contour_items(contours), start=1)
               if (points := _points(contour)) is not None]
    contour_list = [np.rint(points).astype(np.int32) for _, points in indexed]
    canvas = _reference_canvas(reference_image)
    if canvas is None:
        if contour_list:
            canvas, contour_list = _dark_fallback_canvas(contour_list)
        else:
            canvas = np.full((96, 128, 3), _DARK_BACKGROUND_BGR, dtype=np.uint8)
    if canvas is None:
        return None
    height, width = canvas.shape[:2]
    thickness = max(1, int(round(min(height, width) / 260.0)))
    try:
        cv2.drawContours(
            canvas,
            contour_list,
            -1,
            (0, 0, 0),
            thickness + 2,
            lineType=cv2.LINE_AA,
        )
        # IDs are labels only; never write them into a computational image.
        # Match the bounded measurement rows while preserving original indices.
        font_scale = max(0.4, min(height, width) / 600.0)
        for (identifier, _), contour in zip(indexed[:_MAX_MEASUREMENT_ROWS], contour_list):
            x, y, w, h = cv2.boundingRect(contour)
            label = str(identifier)
            (label_w, label_h), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
            origin = (max(0, min(width - label_w - 1, x + w // 2)),
                      max(label_h, min(height - baseline - 1, y + h // 2)))
            cv2.putText(canvas, label, origin, cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                        (0, 0, 0), thickness + 3, cv2.LINE_AA)
            cv2.putText(canvas, label, origin, cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                        _CONTOUR_COLOR_BGR, max(1, thickness), cv2.LINE_AA)
        cv2.drawContours(
            canvas,
            contour_list,
            -1,
            _CONTOUR_COLOR_BGR,
            thickness,
            lineType=cv2.LINE_AA,
        )
    except cv2.error:
        return None
    return _bgr_to_qimage(canvas)


__all__ = ["CONTOUR_MEASUREMENTS_FORMAT", "build_contour_measurements", "build_contours_preview_qimage"]
