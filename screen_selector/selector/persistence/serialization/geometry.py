"""Serialization: geometry."""

from __future__ import annotations

from typing import Any, Dict

from screen_selector.selector.domain.features import (
    CoordinateSpace,
    FeatureGeometry,
    FeaturePoint,
)


def feature_point_to_dict(point: FeaturePoint | None) -> Dict[str, Any]:
    if point is None:
        return {}
    return {
        "x": int(point.x),
        "y": int(point.y),
        "space": (
            point.space.value
            if isinstance(point.space, CoordinateSpace)
            else str(point.space)
        ),
        "units": "px",
        "origin": "top_left",
    }


def feature_point_from_dict(data: Dict[str, Any] | None) -> FeaturePoint | None:
    if not isinstance(data, dict) or "x" not in data or "y" not in data:
        return None
    coordinate_space = str(data.get("space") or "").strip()
    if not coordinate_space:
        raise ValueError("Feature point coordinate space is required.")
    return FeaturePoint(
        x=int(data.get("x", 0) or 0),
        y=int(data.get("y", 0) or 0),
        space=CoordinateSpace.from_string(coordinate_space),
    )


def feature_geometry_to_dict(geometry: FeatureGeometry | None) -> Dict[str, Any]:
    if geometry is None:
        return {}
    return geometry.geometry_v1.to_payload()


def feature_geometry_from_dict(data: Dict[str, Any] | None) -> FeatureGeometry | None:
    if not isinstance(data, dict):
        return None
    from screen_selector.selector.domain.geometry import GeometryV1

    return FeatureGeometry.from_geometry_v1(GeometryV1.from_payload(data))
