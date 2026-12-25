"""Serialization: features."""

from __future__ import annotations

from typing import Any, Dict

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.semantic_command_audit import (
    compact_properties_for_project,
)

from .feature_assets import (
    _asset_slot_for_role,
    _feature_asset_seed_from_feature,
    _merge_asset_meta,
    _ref_from_asset_meta,
    feature_assets_from_feature_data,
    normalize_pattern_contract,
)
from .geometry import (
    feature_geometry_from_dict,
    feature_geometry_to_dict,
    feature_point_from_dict,
    feature_point_to_dict,
)


def feature_assets_from_feature(
    feature: ImagePrimitiveFeature | None,
) -> list[Dict[str, Any]]:
    if not isinstance(feature, ImagePrimitiveFeature):
        return []
    return feature_assets_from_feature_data(image_primitive_feature_to_dict(feature))


def feature_asset_envelope_for_slot(
    feature: ImagePrimitiveFeature | Dict[str, Any] | None,
    slot: str,
) -> Dict[str, Any]:
    if isinstance(feature, ImagePrimitiveFeature):
        assets = feature_assets_from_feature(feature)
    elif isinstance(feature, dict):
        assets = feature_assets_from_feature_data(feature)
    else:
        assets = []
    normalized_slot = _asset_slot_for_role(slot)
    for raw in assets:
        if not isinstance(raw, dict):
            continue
        raw_slot = _asset_slot_for_role(raw.get("kind") or raw.get("role") or "")
        if raw_slot == normalized_slot:
            return dict(raw)
    return {}


def image_primitive_feature_to_dict(feature: ImagePrimitiveFeature) -> Dict[str, Any]:
    kind = (
        feature.kind.value
        if isinstance(feature.kind, FeatureKind)
        else str(feature.kind)
    )
    data: Dict[str, Any] = {
        "id": feature.id,
        "kind": kind,
        "name": feature.name,
        "created_at": feature.created_at,
        "updated_at": feature.updated_at,
    }
    if feature.display_id:
        data["display_id"] = feature.display_id
    if feature.description_human:
        data["description_human"] = feature.description_human
    if feature.geometry is not None:
        data["geometry"] = feature_geometry_to_dict(feature.geometry)
    if feature.point is not None:
        data["point"] = feature_point_to_dict(feature.point)
    if feature.color:
        data["color"] = dict(feature.color)
    if feature.summary:
        data["summary"] = dict(feature.summary)
    if feature.kind == FeatureKind.PATTERN or feature.pattern:
        data["pattern"] = normalize_pattern_contract(feature.pattern)
    if feature.grid:
        data["grid"] = dict(feature.grid)
    if feature.diff:
        data["diff"] = dict(feature.diff)
    if feature.base_feature_id:
        data["base_feature_id"] = feature.base_feature_id
    if feature.compare_feature_id:
        data["compare_feature_id"] = feature.compare_feature_id
    if feature.target_point is not None:
        data["target_point"] = feature_point_to_dict(feature.target_point)
    if feature.target_offset:
        data["target_offset"] = dict(feature.target_offset)
    asset_seed = _feature_asset_seed_from_feature(feature)
    if asset_seed:
        assets = feature_assets_from_feature_data(asset_seed)
        if assets:
            data["assets"] = assets
    if feature.source:
        data["source"] = dict(feature.source)
    if feature.owner_element_id:
        data["owner_element_id"] = feature.owner_element_id
    if feature.authoring_selector_mode:
        data["authoring_selector_mode"] = feature.authoring_selector_mode
    if feature.tags:
        data["tags"] = list(feature.tags)
    properties = compact_properties_for_project(feature.properties)
    if properties:
        data["properties"] = properties
    return data


def image_primitive_feature_from_dict(data: Dict[str, Any]) -> ImagePrimitiveFeature:
    feature_id = str(data.get("id") or "").strip()
    if not feature_id:
        raise ValueError("Image primitive feature id is required.")
    kind_value = str(data.get("kind") or "").strip()
    if not kind_value:
        raise ValueError(f"Image primitive feature {feature_id!r} has no kind.")
    feature_kind = FeatureKind.from_string(kind_value)
    asset_meta = _merge_asset_meta(data.get("asset_meta"), data.get("assets"))
    feature = ImagePrimitiveFeature(
        id=feature_id,
        display_id=str(data.get("display_id") or ""),
        kind=feature_kind,
        name=str(data.get("name") or ""),
        description_human=str(
            data.get("description_human")
            or dict(data.get("properties") or {}).get("description")
            or ""
        ),
        geometry=feature_geometry_from_dict(data.get("geometry")),
        point=feature_point_from_dict(data.get("point")),
        color=dict(data.get("color") or {}),
        summary=dict(data.get("summary") or {}),
        pattern=(
            normalize_pattern_contract(data.get("pattern") or {})
            if (feature_kind == FeatureKind.PATTERN or data.get("pattern"))
            else {}
        ),
        grid=dict(data.get("grid") or {}),
        diff=dict(data.get("diff") or {}),
        base_feature_id=str(data.get("base_feature_id") or ""),
        compare_feature_id=str(data.get("compare_feature_id") or ""),
        target_point=feature_point_from_dict(data.get("target_point")),
        target_offset=dict(data.get("target_offset") or {}),
        asset_ref=str(
            _ref_from_asset_meta(asset_meta, "crop") or data.get("asset_ref") or ""
        ),
        mask_ref=str(
            _ref_from_asset_meta(asset_meta, "mask") or data.get("mask_ref") or ""
        ),
        preview_ref=str(
            _ref_from_asset_meta(asset_meta, "preview") or data.get("preview_ref") or ""
        ),
        asset_meta=asset_meta,
        source=dict(data.get("source") or {}),
        owner_element_id=str(data.get("owner_element_id") or ""),
        authoring_selector_mode=str(data.get("authoring_selector_mode") or ""),
        tags=[str(item) for item in list(data.get("tags") or [])],
        properties=dict(data.get("properties") or {}),
        created_at=str(data.get("created_at") or ""),
        updated_at=str(data.get("updated_at") or ""),
    )
    if not feature.created_at:
        feature.created_at = feature.updated_at
    if not feature.updated_at:
        feature.updated_at = feature.created_at
    return feature
