"""Finite object records and deterministic filtering in the input pixel space."""

from __future__ import annotations

import math

MAX_DETECTIONS = 10_000
MAX_BYTES = 64 * 1024 * 1024
SORT_ORDERS = ("input", "score", "area", "left_to_right", "top_to_bottom")
FILTER_DEFAULTS = {
    "labels": "", "min_score": 0.0, "min_area": 0.0, "max_area": 0.0,
    "sort_by": "input", "max_objects": 0,
}


def _copy_json(value, budget, depth=0):
    budget[0] += 1
    if depth > 32 or budget[0] > 1_000_000:
        raise ValueError("Detection metadata nesting/item limit exceeded.")
    if value is None or type(value) is bool:
        return value
    if type(value) in (int, float):
        return _number(value, "Detection metadata")
    if isinstance(value, str):
        budget[1] += len(value.encode("utf-8"))
        if budget[1] > MAX_BYTES:
            raise ValueError("Detection metadata byte limit exceeded.")
        return value
    if isinstance(value, (list, tuple)):
        return [_copy_json(item, budget, depth + 1) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {_copy_json(key, budget, depth + 1): _copy_json(item, budget, depth + 1)
                for key, item in value.items()}
    raise ValueError("Detection records must contain finite JSON data with text keys.")


def _number(value, name):
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number.")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number.")
    return value


def detection_bbox(record):
    """Return xyxy without mutating the record; undeclared format means xyxy."""
    bbox = record.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("Each detection needs a four-number bbox.")
    a, b, c, d = (_number(value, "bbox") for value in bbox)
    mode = record.get("bbox_format", "xyxy")
    if mode == "xywh":
        if c < 0 or d < 0:
            raise ValueError("Detection width and height cannot be negative.")
        c, d = _number(a + c, "bbox right"), _number(b + d, "bbox bottom")
    elif mode != "xyxy":
        raise ValueError("Detection bbox_format must be xyxy or xywh.")
    if c < a or d < b:
        raise ValueError("Detection bbox edges are reversed.")
    return a, b, c, d


def copy_detection_records(payload):
    """Validate geometry and copy finite JSON, preserving IDs and extra fields.

    An aggregate count is not an object collection. This contract introduces no
    track IDs and does not remap coordinates; CVFrame owns source and mapping.
    """
    if not isinstance(payload, (list, tuple)) or len(payload) > MAX_DETECTIONS:
        raise ValueError(f"Detections must be a list of at most {MAX_DETECTIONS} object records.")
    records = _copy_json(payload, [0, 0])
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"Detection {index} must be an object record.")
        detection_bbox(record)
        record.setdefault("bbox_format", "xyxy")
        for key in ("score", "confidence"):
            if key in record and not 0 <= _number(record[key], key) <= 1:
                raise ValueError(f"Detection {key} must be between 0 and 1.")
        if "score" in record and "confidence" in record and record["score"] != record["confidence"]:
            raise ValueError("Detection score and confidence disagree.")
        if "confidence" in record:
            record.setdefault("score", record["confidence"])
        if "class_id" in record and (type(record["class_id"]) is not int or record["class_id"] < 0):
            raise ValueError("Detection class_id must be a nonnegative integer.")
        if "label" in record and not isinstance(record["label"], str):
            raise ValueError("Detection label must be text.")
        if "id" in record and (not isinstance(record["id"], str) or not record["id"]):
            raise ValueError("Detection id must be nonempty text.")
    return records


def validate_filter_params(params):
    if not isinstance(params, dict) or set(params) - set(FILTER_DEFAULTS):
        raise ValueError("Unknown detection filter parameters.")
    values = {**FILTER_DEFAULTS, **params}
    if not isinstance(values["labels"], str):
        raise ValueError("Class labels must be comma-separated text.")
    if not 0 <= _number(values["min_score"], "Minimum confidence") <= 1:
        raise ValueError("Minimum confidence must be between 0 and 1.")
    minimum = _number(values["min_area"], "Minimum area")
    maximum = _number(values["max_area"], "Maximum area")
    if minimum < 0 or maximum < 0 or (maximum > 0 and maximum < minimum):
        raise ValueError("Area bounds must be nonnegative; maximum must be zero or at least minimum.")
    if values["sort_by"] not in SORT_ORDERS:
        raise ValueError("Unknown detection sort order.")
    limit = values["max_objects"]
    if type(limit) is not int or not 0 <= limit <= MAX_DETECTIONS:
        raise ValueError(f"Object limit must be an integer from 0 to {MAX_DETECTIONS}.")
    return values


def filter_detections(payload, params):
    """Filter before sort and limit. Equal keys retain the producer's order."""
    values = validate_filter_params(params)
    records = copy_detection_records(payload)
    labels = {label.strip() for label in values["labels"].split(",") if label.strip()}
    order = values["sort_by"]
    need_score = values["min_score"] > 0 or order == "score"
    selected = []
    for record in records:
        if labels and "label" not in record:
            raise ValueError("Class filtering requires a label on every detection.")
        if need_score and "score" not in record:
            raise ValueError("Confidence filtering or sorting requires a score on every detection.")
        left, top, right, bottom = detection_bbox(record)
        area = _number((right - left) * (bottom - top), "Bounding box area")
        if labels and record["label"] not in labels:
            continue
        if need_score and record["score"] < values["min_score"]:
            continue
        if area < values["min_area"] or (values["max_area"] > 0 and area > values["max_area"]):
            continue
        key = {"input": 0, "score": -record.get("score", 0), "area": -area,
               "left_to_right": left, "top_to_bottom": top}[order]
        selected.append((key, record))
    if order != "input":
        selected.sort(key=lambda item: item[0])
    if values["max_objects"]:
        selected = selected[:values["max_objects"]]
    return [record for _, record in selected]
