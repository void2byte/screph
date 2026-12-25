"""Geometry helpers for primitive image features."""

from __future__ import annotations

from typing import Iterable, Tuple


from .features import FeatureGeometry, FeaturePoint


def normalize_bbox(x1: float, y1: float, x2: float, y2: float) -> dict[str, int]:
    left = int(round(min(float(x1), float(x2))))
    top = int(round(min(float(y1), float(y2))))
    right = int(round(max(float(x1), float(x2))))
    bottom = int(round(max(float(y1), float(y2))))
    return {
        "x": left,
        "y": top,
        "w": max(0, right - left),
        "h": max(0, bottom - top),
    }




def geometry_from_points(
    points: Iterable[tuple[float, float]],
    geometry_type: str = "polygon",
) -> FeatureGeometry:
    tuples: list[Tuple[float, float]] = []
    for x, y in points:
        tuples.append((float(x), float(y)))
    if not tuples:
        return FeatureGeometry(type=geometry_type, bbox={"x": 0, "y": 0, "w": 0, "h": 0})
    xs = [p[0] for p in tuples]
    ys = [p[1] for p in tuples]
    return FeatureGeometry(
        type=str(geometry_type or "polygon"),
        bbox=normalize_bbox(min(xs), min(ys), max(xs), max(ys)),
        points=tuples,
    )




def target_offset(geometry: FeatureGeometry | None, point: FeaturePoint | None) -> dict[str, int]:
    if geometry is None or point is None:
        return {}
    return {
        "dx": int(point.x) - int(geometry.x),
        "dy": int(point.y) - int(geometry.y),
    }


def grow_geometry(geometry: FeatureGeometry, pixels: int) -> FeatureGeometry:
    return FeatureGeometry.from_geometry_v1(
        geometry.geometry_v1.grown(int(pixels))
    )


def adjacent_geometry(
    geometry: FeatureGeometry,
    side: str,
    size: int,
) -> FeatureGeometry:
    amount = max(0, int(size))
    side_key = str(side or "").strip().lower()
    if side_key == "left":
        bbox = {"x": geometry.x - amount, "y": geometry.y, "w": amount, "h": geometry.h}
    elif side_key == "right":
        bbox = {"x": geometry.x + geometry.w, "y": geometry.y, "w": amount, "h": geometry.h}
    elif side_key == "above":
        bbox = {"x": geometry.x, "y": geometry.y - amount, "w": geometry.w, "h": amount}
    elif side_key == "below":
        bbox = {"x": geometry.x, "y": geometry.y + geometry.h, "w": geometry.w, "h": amount}
    else:
        bbox = dict(geometry.bbox)
    return FeatureGeometry(type="rect", bbox=bbox)
