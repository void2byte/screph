"""Serialization: feature matches."""

from __future__ import annotations

import uuid
from typing import Any, Dict

from screen_selector.selector.domain.features import FeatureMatch
from screen_selector.selector.domain.semantic_command_audit import (
    compact_properties_for_project,
)

from .contracts import _FEATURE_COORDINATE_SPACE_ALIASES
from .geometry import feature_point_from_dict, feature_point_to_dict


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def _feature_match_bbox_from_dict(data: Dict[str, Any]) -> Dict[str, int]:
    raw = data.get("bbox")
    if not isinstance(raw, dict):
        geometry = data.get("geometry")
        raw = geometry.get("bbox") if isinstance(geometry, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    return {
        "x": int(raw.get("x", raw.get("x1", 0)) or 0),
        "y": int(raw.get("y", raw.get("y1", 0)) or 0),
        "w": int(raw.get("w", raw.get("width", 0)) or 0),
        "h": int(raw.get("h", raw.get("height", 0)) or 0),
    }


def _feature_match_coordinate_contract(
    payload: Dict[str, Any] | None,
) -> Dict[str, Any]:
    contract = dict(payload or {}) if isinstance(payload, dict) else {}
    contract["space"] = _FEATURE_COORDINATE_SPACE_ALIASES.get(
        str(contract.get("space") or "").strip().lower(),
        "screenshot_raw_px",
    )
    contract["units"] = str(contract.get("units") or "px")
    contract["origin"] = str(contract.get("origin") or "top_left")
    return contract


def _feature_match_source_image(
    payload: Dict[str, Any] | None,
    coordinate_contract: Dict[str, Any] | None,
) -> Dict[str, Any]:
    raw = dict(payload or {}) if isinstance(payload, dict) else {}
    contract = dict(coordinate_contract or {})
    result = {
        "source_image_id": str(
            raw.get("source_image_id")
            or raw.get("id")
            or contract.get("source_image_id")
            or ""
        ),
        "screenshot_id": str(
            raw.get("screenshot_id")
            or raw.get("source_screenshot_id")
            or contract.get("source_screenshot_id")
            or ""
        ),
        "source_image_ref": str(
            raw.get("source_image_ref")
            or raw.get("ref")
            or raw.get("path")
            or contract.get("source_image_ref")
            or ""
        ),
        "source_image_sha256": str(
            raw.get("source_image_sha256")
            or raw.get("sha256")
            or contract.get("source_image_sha256")
            or ""
        ),
    }
    return {
        key: value for key, value in result.items() if value not in (None, "", {}, [])
    }


def _feature_match_source_image_from_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    source_image = data.get("source_image")
    if isinstance(source_image, dict):
        return _feature_match_source_image(
            source_image,
            data.get("coordinate_contract"),
        )
    return _feature_match_source_image(
        {
            "source_image_id": data.get("source_image_id"),
            "screenshot_id": data.get("screenshot_id"),
            "source_image_ref": data.get("source_image_ref"),
            "source_image_sha256": data.get("source_image_sha256"),
        },
        data.get("coordinate_contract"),
    )


def feature_match_to_dict(
    match: FeatureMatch,
    *,
    coordinate_contract: Dict[str, Any] | None = None,
    source_image: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    match_coordinate_contract = _feature_match_coordinate_contract(
        coordinate_contract or match.coordinate_contract
    )
    match_source_image = _feature_match_source_image(
        source_image or match.source_image,
        match_coordinate_contract,
    )
    data: Dict[str, Any] = {
        "id": str(match.id or ""),
        "feature_id": str(match.feature_id or ""),
        "kind": str(match.kind or "manual_match"),
        "bbox": {
            "x": int(match.bbox.get("x", 0) or 0),
            "y": int(match.bbox.get("y", 0) or 0),
            "w": int(match.bbox.get("w", 0) or 0),
            "h": int(match.bbox.get("h", 0) or 0),
        },
        "score": float(match.score),
        "source": str(match.source or "manual_selection"),
        "coordinate_contract": match_coordinate_contract,
        "created_at": str(match.created_at or ""),
        "updated_at": str(match.updated_at or ""),
    }
    if match_source_image:
        data["source_image"] = match_source_image
    if match.target_point is not None:
        data["target_point"] = feature_point_to_dict(match.target_point)
    if match.description_human:
        data["description_human"] = str(match.description_human)
    properties = compact_properties_for_project(match.properties)
    if properties:
        data["properties"] = properties
    return data


def feature_match_from_dict(data: Dict[str, Any]) -> FeatureMatch:
    match = FeatureMatch(
        id=str(data.get("id") or f"match_{uuid.uuid4().hex[:12]}"),
        feature_id=str(data.get("feature_id") or ""),
        kind=str(data.get("kind") or "manual_match"),
        bbox=_feature_match_bbox_from_dict(data),
        score=_safe_float(data.get("score"), 1.0),
        target_point=feature_point_from_dict(data.get("target_point")),
        source=str(data.get("source") or "manual_selection"),
        coordinate_contract=_feature_match_coordinate_contract(
            data.get("coordinate_contract")
        ),
        source_image=_feature_match_source_image_from_dict(data),
        description_human=str(
            data.get("description_human")
            or dict(data.get("properties") or {}).get("description")
            or ""
        ),
        properties=dict(data.get("properties") or {}),
        created_at=str(data.get("created_at") or ""),
        updated_at=str(data.get("updated_at") or ""),
    )
    if not match.created_at:
        match.created_at = match.updated_at
    if not match.updated_at:
        match.updated_at = match.created_at
    return match
