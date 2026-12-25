"""Static sampling helpers for primitive image features."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QColor, QImage, QPixmap

from .features import FeatureGeometry, FeaturePoint


def _safe_image(image_source: QPixmap | QImage | None) -> QImage | None:
    if image_source is None or image_source.isNull():
        return None
    image = image_source if isinstance(image_source, QImage) else image_source.toImage()
    if image.isNull():
        return None
    return QImage(image)


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{int(r):02X}{int(g):02X}{int(b):02X}"


def color_payload(color: QColor) -> dict[str, Any]:
    r, g, b, _ = color.getRgb()
    h, s, v, _ = color.getHsv()
    return {
        "rgb": [int(r), int(g), int(b)],
        "hex": _rgb_to_hex(r, g, b),
        "hsv": [int(h if h >= 0 else 0), int(s), int(v)],
    }


def sample_pixel_color(pixmap: QPixmap | None, point: FeaturePoint) -> dict[str, Any]:
    image = _safe_image(pixmap)
    if image is None:
        return {}
    x = max(0, min(int(point.x), image.width() - 1))
    y = max(0, min(int(point.y), image.height() - 1))
    return color_payload(image.pixelColor(x, y))


def summarize_region(pixmap: QPixmap | None, geometry: FeatureGeometry) -> dict[str, Any]:
    image = _safe_image(pixmap)
    canonical = geometry.geometry_v1
    bounds = canonical.bounds
    if image is None or bounds.width <= 0 or bounds.height <= 0:
        return {}
    x1 = max(0, int(bounds.left))
    y1 = max(0, int(bounds.top))
    x2 = min(image.width(), int(bounds.right))
    y2 = min(image.height(), int(bounds.bottom))
    if x2 <= x1 or y2 <= y1:
        return {}

    mask = canonical.rasterize(x2 - x1, y2 - y1, offset=(x1, y1))
    step_x = max(1, (x2 - x1) // 32)
    step_y = max(1, (y2 - y1) // 32)
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    for y in range(y1, y2, step_y):
        for x in range(x1, x2, step_x):
            if not mask[y - y1][x - x1]:
                continue
            c = image.pixelColor(x, y)
            rs.append(c.red())
            gs.append(c.green())
            bs.append(c.blue())

    if not rs:
        return {}
    mean = [
        int(round(sum(rs) / len(rs))),
        int(round(sum(gs) / len(gs))),
        int(round(sum(bs) / len(bs))),
    ]
    return {
        "area_px": sum(sum(row) for row in mask),
        "mean_rgb": mean,
        "dominant_hex": [_rgb_to_hex(*mean)],
        "sample_count": len(rs),
    }


def summarize_grid(
    pixmap: QPixmap | QImage | None,
    geometry: FeatureGeometry,
    *,
    rows: int,
    cols: int,
) -> dict[str, Any]:
    image = _safe_image(pixmap)
    row_count = max(1, int(rows or 1))
    col_count = max(1, int(cols or 1))
    if image is None or geometry.w <= 0 or geometry.h <= 0:
        return {"rows": row_count, "cols": col_count, "cells": []}

    cells: list[dict[str, Any]] = []
    cell_w = max(1.0, float(geometry.w) / float(col_count))
    cell_h = max(1.0, float(geometry.h) / float(row_count))
    for row in range(row_count):
        for col in range(col_count):
            cx = int(round(geometry.x + (col + 0.5) * cell_w))
            cy = int(round(geometry.y + (row + 0.5) * cell_h))
            point = FeaturePoint(cx, cy)
            color = sample_pixel_color(pixmap, point)
            cells.append(
                {
                    "row": row,
                    "col": col,
                    "center": {"x": cx, "y": cy},
                    "rgb": color.get("rgb", []),
                    "hex": color.get("hex", ""),
                }
            )
    return {"rows": row_count, "cols": col_count, "cells": cells}


def summarize_static_diff(
    pixmap: QPixmap | QImage | None,
    base_geometry: FeatureGeometry,
    compare_geometry: FeatureGeometry,
    *,
    threshold: int = 16,
) -> dict[str, Any]:
    image = _safe_image(pixmap)
    limit = max(0, min(255, int(threshold)))
    if image is None:
        return {}

    base = _clamped_rect(image, base_geometry)
    compare = _clamped_rect(image, compare_geometry)
    width = min(base["w"], compare["w"])
    height = min(base["h"], compare["h"])
    if width <= 0 or height <= 0:
        return {}

    changed_pixels = 0
    delta_sum = 0
    max_delta = 0
    for row in range(height):
        by = base["y"] + row
        cy = compare["y"] + row
        for col in range(width):
            b = image.pixelColor(base["x"] + col, by)
            c = image.pixelColor(compare["x"] + col, cy)
            delta = max(
                abs(b.red() - c.red()),
                abs(b.green() - c.green()),
                abs(b.blue() - c.blue()),
            )
            delta_sum += delta
            max_delta = max(max_delta, delta)
            if delta > limit:
                changed_pixels += 1

    compared_pixels = int(width * height)
    return {
        "algorithm": "abs_rgb_max_channel",
        "threshold": limit,
        "changed_pixels": int(changed_pixels),
        "compared_pixels": compared_pixels,
        "diff_percent": round((changed_pixels / compared_pixels) * 100.0, 4),
        "mean_delta": round(delta_sum / compared_pixels, 4),
        "max_delta": int(max_delta),
        "size_policy": "min_overlap",
        "ignored_alpha": True,
        "compared_size": {"w": int(width), "h": int(height)},
        "base_bbox": base,
        "compare_bbox": compare,
    }


def _clamped_rect(image: QImage, geometry: FeatureGeometry) -> dict[str, int]:
    x1 = max(0, int(geometry.x))
    y1 = max(0, int(geometry.y))
    x2 = min(image.width(), int(geometry.x + geometry.w))
    y2 = min(image.height(), int(geometry.y + geometry.h))
    return {
        "x": x1,
        "y": y1,
        "w": max(0, x2 - x1),
        "h": max(0, y2 - y1),
    }
