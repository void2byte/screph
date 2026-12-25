from __future__ import annotations

from typing import Any, Dict

import cv2
import numpy as np

from .step_helpers import uav_payload as _uav_payload


def _equalize_luma(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return cv2.equalizeHist(img)
    ycrcb = cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)
    ycrcb[:, :, 0] = cv2.equalizeHist(ycrcb[:, :, 0])
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)


def _clahe_luma(
    img: np.ndarray, *, clip_limit: float, tile_grid_size: int
) -> np.ndarray:
    clahe = cv2.createCLAHE(
        clipLimit=float(clip_limit),
        tileGridSize=(int(tile_grid_size), int(tile_grid_size)),
    )
    if img.ndim == 2:
        return clahe.apply(img)
    ycrcb = cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)
    ycrcb[:, :, 0] = clahe.apply(ycrcb[:, :, 0])
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)


def _uav_roi(uav: dict[str, Any]) -> dict[str, Any]:
    preprocessing = dict(uav.get("preprocessing", {}) or {})
    return dict(preprocessing.get("roi", {}) or {})


def _change_bbox_for_current_roi(
    bbox: dict[str, Any],
    *,
    uav: dict[str, Any],
) -> dict[str, float]:
    if not bbox:
        return {}
    try:
        x1 = float(bbox.get("x", 0.0))
        y1 = float(bbox.get("y", 0.0))
        x2 = x1 + float(bbox.get("width", 0.0))
        y2 = y1 + float(bbox.get("height", 0.0))
    except (TypeError, ValueError):
        return {}
    roi = _uav_roi(uav)
    if roi:
        roi_x1 = float(roi.get("x", 0.0) or 0.0)
        roi_y1 = float(roi.get("y", 0.0) or 0.0)
        roi_x2 = roi_x1 + float(roi.get("width", 0.0) or 0.0)
        roi_y2 = roi_y1 + float(roi.get("height", 0.0) or 0.0)
        x1 = max(x1, roi_x1)
        y1 = max(y1, roi_y1)
        x2 = min(x2, roi_x2)
        y2 = min(y2, roi_y2)
        if x2 <= x1 or y2 <= y1:
            return {}
        x1 -= roi_x1
        x2 -= roi_x1
        y1 -= roi_y1
        y2 -= roi_y1
    if x2 <= x1 or y2 <= y1:
        return {}
    return {
        "x": x1,
        "y": y1,
        "width": x2 - x1,
        "height": y2 - y1,
    }


def _validate_temporal_timestamps(
    *,
    current: dict[str, Any],
    reference: dict[str, Any],
    params: Dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    expected_values = {
        "current_timestamp_ms": params.get("expected_current_timestamp_ms"),
        "reference_timestamp_ms": params.get("expected_reference_timestamp_ms"),
    }
    actual_values = {
        "current_timestamp_ms": current.get("timestamp_ms"),
        "reference_timestamp_ms": reference.get("timestamp_ms"),
    }
    if all(value in (None, "") for value in expected_values.values()):
        return None
    normalized: dict[str, float] = {}
    for key, expected in expected_values.items():
        actual = actual_values[key]
        try:
            expected_number = float(expected)
            actual_number = float(actual)
        except (TypeError, ValueError):
            return (
                "detect_changes requires finite frame timestamps from the "
                "temporal contract.",
                {"field": key, "expected": expected, "actual": actual},
            )
        if not np.isfinite(expected_number) or not np.isfinite(actual_number):
            return (
                "detect_changes requires finite frame timestamps from the "
                "temporal contract.",
                {"field": key, "expected": expected, "actual": actual},
            )
        if abs(expected_number - actual_number) > 1e-6:
            return (
                "detect_changes frame timestamp does not match the temporal contract.",
                {"field": key, "expected": expected_number, "actual": actual_number},
            )
        normalized[key] = actual_number
    if normalized["current_timestamp_ms"] <= normalized["reference_timestamp_ms"]:
        return (
            "detect_changes current frame timestamp must be later than the "
            "reference frame timestamp.",
            normalized,
        )
    return None


def _valid_image(img: Any) -> bool:
    return isinstance(img, np.ndarray) and img.size > 0 and img.ndim in {2, 3}


def _threshold_blob_detections(
    image: np.ndarray,
    *,
    threshold: int,
    min_area: float,
    class_label: str,
    backend: str,
    frame_id: str,
    timestamp_ms: object,
    frame_order: int,
    detection_id_prefix: str,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    _used, mask = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask)
    detections: list[dict[str, Any]] = []
    for label in range(1, count):
        area = float(stats[label, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        x = int(stats[label, cv2.CC_STAT_LEFT])
        y = int(stats[label, cv2.CC_STAT_TOP])
        width = int(stats[label, cv2.CC_STAT_WIDTH])
        height = int(stats[label, cv2.CC_STAT_HEIGHT])
        detections.append(
            {
                "detection_id": (f"{detection_id_prefix}_{len(detections) + 1:06d}"),
                "frame_id": str(frame_id or "").strip(),
                "timestamp_ms": timestamp_ms,
                "frame_order": int(frame_order),
                "class_label": str(class_label or "object"),
                "confidence": 1.0,
                "space": "frame_px",
                "bbox_format": "xywh",
                "bbox": {
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                },
                "centroid": {
                    "x": float(centroids[label, 0]),
                    "y": float(centroids[label, 1]),
                },
                "area_px2": area,
                "backend": backend,
            }
        )
    return detections, mask


def _frame_id(state: Dict[str, Any]) -> str:
    frame = dict(_uav_payload(state).get("frame", {}) or {})
    return str(frame.get("frame_id") or frame.get("source_ref") or "frame")


def _timestamp_ms(state: Dict[str, Any]) -> float | None:
    frame = dict(_uav_payload(state).get("frame", {}) or {})
    value = frame.get("timestamp_ms", frame.get("mission_time"))
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _has_frame_time(frame: dict[str, Any]) -> bool:
    return frame.get("timestamp_ms") not in (None, "") or frame.get(
        "mission_time"
    ) not in (None, "")


def _classes(value: Any) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        values = [str(item).strip() for item in value]
    else:
        values = [item.strip() for item in str(value or "object").split(",")]
    out = tuple(item for item in values if item)
    return out or ("object",)


def _text_param(params: Dict[str, Any], key: str) -> str:
    return str(params.get(key) or "").strip()


def _telemetry_contract(uav: dict[str, Any]) -> dict[str, Any]:
    source_bundle = dict(uav.get("source_bundle", {}) or {})
    telemetry = dict(uav.get("telemetry", {}) or {})
    if source_bundle.get("telemetry_ref"):
        telemetry.setdefault("telemetry_ref", source_bundle.get("telemetry_ref"))
    metadata = dict(source_bundle.get("metadata", {}) or {})
    if isinstance(metadata.get("telemetry"), dict):
        telemetry.update(dict(metadata.get("telemetry") or {}))
    return telemetry


def _calibration_contract(uav: dict[str, Any]) -> dict[str, Any]:
    source_bundle = dict(uav.get("source_bundle", {}) or {})
    calibration = dict(uav.get("calibration", {}) or {})
    if source_bundle.get("calibration_ref"):
        calibration.setdefault("calibration_ref", source_bundle.get("calibration_ref"))
    metadata = dict(source_bundle.get("metadata", {}) or {})
    if isinstance(metadata.get("calibration"), dict):
        calibration.update(dict(metadata.get("calibration") or {}))
    return calibration


def _map_pixel_to_wgs84(
    transform: dict[str, Any], x: float, y: float
) -> tuple[float, float]:
    if isinstance(transform.get("affine"), (list, tuple)):
        values = [float(item) for item in transform["affine"]]
        if len(values) != 6:
            raise ValueError("affine transform must contain 6 values.")
        lon = values[0] + values[1] * x + values[2] * y
        lat = values[3] + values[4] * x + values[5] * y
        return float(lon), float(lat)
    lon_origin = float(transform.get("origin_lon"))
    lat_origin = float(transform.get("origin_lat"))
    lon_per_px = float(transform.get("lon_per_px"))
    lat_per_px = float(transform.get("lat_per_px"))
    return lon_origin + lon_per_px * x, lat_origin + lat_per_px * y
