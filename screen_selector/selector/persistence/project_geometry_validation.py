"""Strict validation for current canonical-project Geometry V1 payloads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from screen_selector.selector.domain.geometry import GeometryV1


PROJECT_SCHEMA_VERSION = "0.3.0"


def validate_current_project_geometry_payloads(
    payload: Mapping[str, Any],
    *,
    max_errors: int = 100,
) -> tuple[str, ...]:
    if str(payload.get("schema_version") or "").strip() != PROJECT_SCHEMA_VERSION:
        return ("$.schema_version: Geometry V1 validation requires project schema 0.3.0",)
    errors: list[str] = []
    for index, element in enumerate(payload.get("gui_elements") or []):
        if not isinstance(element, Mapping):
            continue
        try:
            geometry = GeometryV1.from_payload(element.get("geometry"))
            bbox = element.get("bounding_box")
            if not isinstance(bbox, Mapping) or dict(bbox) != _element_bbox(geometry):
                raise ValueError("bounding_box must equal the Geometry V1 bbox projection")
        except (TypeError, ValueError) as exc:
            errors.append(f"$.gui_elements[{index}].geometry: {exc}")
    for index, feature in enumerate(payload.get("image_features") or []):
        if not isinstance(feature, Mapping) or feature.get("geometry") is None:
            continue
        try:
            GeometryV1.from_payload(feature.get("geometry"))
        except (TypeError, ValueError) as exc:
            errors.append(f"$.image_features[{index}].geometry: {exc}")
    return tuple(errors[: max(1, int(max_errors))])


def _element_bbox(geometry: GeometryV1) -> dict[str, int]:
    bounds = geometry.bounds
    return {
        "x1": int(round(bounds.left)),
        "y1": int(round(bounds.top)),
        "width": int(round(bounds.width)),
        "height": int(round(bounds.height)),
    }


__all__ = ["PROJECT_SCHEMA_VERSION", "validate_current_project_geometry_payloads"]

