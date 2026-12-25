"""Stable metric references at worker/event/ExperimentSpec boundaries."""

from __future__ import annotations


_SPECIAL_REFS = {
    "mask_map50": "metric:mask-map50",
    "mask_map50_95": "metric:mask-map50_95",
    "mask_precision": "metric:mask-precision",
    "mask_recall": "metric:mask-recall",
}
_SPECIAL_NAMES = {value: key for key, value in _SPECIAL_REFS.items()}


def metric_ref_for_name(name: str) -> str:
    normalized = str(name).strip()
    if not normalized:
        raise ValueError("metric name must not be empty")
    if normalized.startswith("metric:"):
        return normalized
    return _SPECIAL_REFS.get(normalized, f"metric:{normalized}")


def metric_name_for_ref(metric_ref: str) -> str:
    normalized = str(metric_ref).strip()
    if not normalized.startswith("metric:"):
        raise ValueError("metric reference must start with metric:")
    return _SPECIAL_NAMES.get(normalized, normalized.split(":", 1)[1])


__all__ = ["metric_name_for_ref", "metric_ref_for_name"]
