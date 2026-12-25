from __future__ import annotations

from typing import Any, Dict

import numpy as np

from ...methods.core.types import CVResult, CVResultStatus


def failure_result(
    step_type: str,
    message: str,
    *,
    code: str = "invalid_uav_action_contract",
    details: dict[str, Any] | None = None,
) -> CVResult:
    return CVResult.failure(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code=code,
        source=step_type,
        details=details,
    )


def uav_payload(state: Dict[str, Any]) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    return dict(data.get("uav", {}) or {})


def frame_index_ref(uav: dict[str, Any]) -> str:
    source_bundle = dict(uav.get("source_bundle", {}) or {})
    metadata = dict(source_bundle.get("metadata", {}) or {})
    return str(
        source_bundle.get("frame_index_ref") or metadata.get("frame_index_ref") or ""
    )


def geo_transform(uav: dict[str, Any]) -> dict[str, Any]:
    source_bundle = dict(uav.get("source_bundle", {}) or {})
    metadata = dict(source_bundle.get("metadata", {}) or {})
    transform = dict(uav.get("geo_transform", {}) or {})
    for key in ("pixel_to_wgs84", "pixel_to_geo", "geo_transform"):
        if isinstance(metadata.get(key), dict):
            transform.update(dict(metadata.get(key) or {}))
    if source_bundle.get("geo_transform_ref"):
        transform.setdefault("transform_ref", source_bundle.get("geo_transform_ref"))
    return transform


def optional_number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number):
        return None
    return number


def keyframe_score(row: dict[str, Any]) -> float:
    blur_score = optional_number(row.get("blur_score")) or 0.0
    mean_luma = optional_number(row.get("mean_luma"))
    exposure_score = 0.0
    if mean_luma is not None:
        exposure_score = max(0.0, 1.0 - abs(mean_luma - 127.5) / 127.5)
    return float(blur_score) + exposure_score


def contour_polygon(contour: Any) -> list[list[float]]:
    array = np.asarray(contour)
    if array.size == 0:
        return []
    points = array.reshape((-1, 2))
    return [[float(x), float(y)] for x, y in points]


def quality_rows(uav: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(item) for item in list(uav.get("quality") or []) if isinstance(item, dict)
    ]
