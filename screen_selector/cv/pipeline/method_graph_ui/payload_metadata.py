"""Inspection metadata projected from the payload's owning frozen CVFrame."""
from __future__ import annotations

from copy import deepcopy
from typing import Callable

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from vision.cv_algorithms.detection_records import copy_detection_records
from ...methods.core.spatial import CVSpatialState, normalize_source_identity
from ...methods.core.types import CVFrame
from ...programmable.values import CVValuePayload
from ..engine import _numpy_image_to_qimage
from ..trace_preview_budget import TRACE_PREVIEW_MAX_HEIGHT, TRACE_PREVIEW_MAX_WIDTH
from .composition_runtime import ROI_BATCH_SCHEMA


def _frame_metadata(frame: CVFrame | None) -> tuple[dict, np.ndarray | None]:
    if not isinstance(frame, CVFrame):
        return {}, None
    image = frame.working_image
    if not isinstance(image, np.ndarray) or image.ndim not in (2, 3) or not image.size:
        return {}, None
    source = dict(normalize_source_identity(frame.data))
    raw = frame.data.get("spatial")
    required = {"base_to_current", "current_to_base", "base_shape", "current_shape", "spatial_generation", "content_generation"}
    if not source or not isinstance(raw, dict) or not required.issubset(raw):
        return {}, None
    try:
        matrices = [np.asarray(raw[key], dtype=float) for key in ("base_to_current", "current_to_base")]
        if any(matrix.shape != (3, 3) or not np.isfinite(matrix).all() for matrix in matrices):
            return {}, None
        state = CVSpatialState.from_data(raw)
        if (state.current_shape[:2] != image.shape[:2]
                or not np.isfinite(np.asarray(state.base_to_current)).all()
                or not np.isfinite(np.asarray(state.current_to_base)).all()):
            return {}, None
    except (ValueError, TypeError, OverflowError, KeyError):
        return {}, None
    return {"source_identity": source, "spatial": state.to_data(),
            "coordinate_space": "input_image_px", "image_size": [int(image.shape[1]), int(image.shape[0])]}, image


def _thumbnail(image: np.ndarray, cache: dict[int, QImage | None]) -> QImage | None:
    key = id(image)
    if key not in cache:
        height, width = image.shape[:2]
        scale = min(1.0, TRACE_PREVIEW_MAX_WIDTH / width, TRACE_PREVIEW_MAX_HEIGHT / height)
        sampled = (cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))),
                              interpolation=cv2.INTER_AREA) if scale < 1 else image)
        cache[key] = _numpy_image_to_qimage(sampled)
    return cache[key]


def _record_geometry(record: object, metadata: dict, *, canonical_detection: bool) -> dict:
    if not metadata or not isinstance(record, dict):
        return {}
    if canonical_detection:
        try:
            record = copy_detection_records([record])[0]
        except (ValueError, TypeError, OverflowError):
            return {}
        space = record.get("coordinate_space", "input_image_px")
    else:
        space = record.get("coordinate_space")
    bbox = record.get("bbox")
    fmt = record.get("bbox_format")
    if not space or not isinstance(fmt, str) or fmt not in {"xyxy", "xywh"} or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return {}
    source = record.get("source_identity", metadata["source_identity"])
    spatial = record.get("spatial", metadata["spatial"])
    return {"bbox": list(bbox), "bbox_format": fmt, "coordinate_space": space,
            "source_identity": deepcopy(source) if isinstance(source, dict) else {},
            "spatial": deepcopy(spatial) if isinstance(spatial, dict) else {}}


def _roi_batch_table(raw: dict, format_value: Callable[[object], str]) -> dict | None:
    items = raw.get("items")
    if not isinstance(items, list):
        return None
    rows, geometry, errors = [], [], []
    source = raw.get("source_identity")
    for index, item in enumerate(items[:200]):
        if not isinstance(item, dict):
            rows.append({"index": str(index), "object_id": "", "status": "invalid",
                         "error": QCoreApplication.translate("CVMethodGraphView", "Некорректная запись ROI"), "outputs": ""})
            geometry.append({})
            errors.append(index)
            continue
        rows.append({"index": str(item.get("index", index)), "object_id": str(item.get("object_id", "")),
                     "status": str(item.get("status", "")), "error": str(item.get("error", ""))[:4096],
                     "outputs": format_value(item.get("outputs", {}))})
        roi = item.get("roi")
        geometry.append({**deepcopy(roi), "source_identity": deepcopy(source)}
                        if isinstance(roi, dict) and isinstance(source, dict) else {})
        if item.get("error") or str(item.get("status", "")) in {"error", "failed", "runtime_error", "user_config_error"}:
            errors.append(index)
    return {"title": QCoreApplication.translate("CVMethodGraphView", "Результаты по объектам"),
            "columns": ["index", "object_id", "status", "error", "outputs"], "rows": rows,
            "total_rows": len(items), "row_geometry": geometry, "error_rows": errors}


def attach_payload_inspection(payload: dict, value: object, *, frame: CVFrame | None,
                              format_value: Callable[[object], str], preview_cache: dict[int, QImage | None]) -> dict:
    """Augment the existing table; computation, payload values and frame stay intact."""
    kind = payload.get("kind")
    raw = value.value if isinstance(value, CVValuePayload) else None
    roi_batch = kind == "values" and isinstance(raw, dict) and raw.get("schema") == ROI_BATCH_SCHEMA
    if kind not in {"detections", "elements"} and not roi_batch:
        return payload
    result = dict(payload)
    if roi_batch:
        result["table"] = _roi_batch_table(raw, format_value) or result.get("table")
        items = raw.get("items")
        if isinstance(items, list):
            failures = sum(not isinstance(item, dict) or bool(item.get("error")) or item.get("status") != "ok" for item in items)
            result["summary"] = QCoreApplication.translate("CVMethodGraphView", "Объектов: {count} · ошибок: {errors}").format(
                count=len(items), errors=failures)
    table = result.get("table")
    if not isinstance(table, dict):
        return result
    metadata, image = _frame_metadata(frame)
    table = dict(table)
    if not roi_batch:
        records = value.get("elements") if isinstance(value, dict) else value
        records = records if isinstance(records, (list, tuple)) else ()
        table["row_geometry"] = [_record_geometry(record, metadata, canonical_detection=kind == "detections")
                                 for record in records[:len(table.get("rows", []))]]
    result["table"] = table
    if metadata and image is not None and any(table.get("row_geometry", [])):
        result["inspection_preview"] = {**metadata, "qimg": _thumbnail(image, preview_cache)}
    return result
