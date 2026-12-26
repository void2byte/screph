"""Agent documents: entities."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .contracts import MAX_NESTED_ITEMS, _ProjectionAudit
from .io import _safe_resource_ref
from .resources import _resource_refs_from_value
from .sanitizing import _drop_empty, _bounded_value, _sequence


def _project_section(
    value: object,
    *,
    source_name: str,
    projector,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> list[dict[str, Any]]:
    values = [item for item in _sequence(value) if isinstance(item, Mapping)]
    limit = int(profile["max_entities_per_section"])
    selected = values[:limit]
    if len(selected) < len(values):
        audit.truncate(source_name)
    audit.section_counts[source_name] = {
        "source": len(values),
        "included": len(selected),
    }
    return [
        projector(item, f"entities.{source_name}[{index}]")
        for index, item in enumerate(selected)
    ]


def _project_element(
    item: Mapping[str, Any],
    *,
    path: str,
    profile: Mapping[str, Any],
    geometry_defaults: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> dict[str, Any]:
    keys = (
        "id",
        "uuid",
        "uuid_val",
        "display_id",
        "name",
        "element_type",
        "type_namespace",
        "type_catalog_id",
        "type_id",
        "description_human",
        "parent_id",
        "children_ids",
    )
    result = _project_generic_entity(
        item,
        path=path,
        keys=keys,
        profile=profile,
        geometry_defaults=geometry_defaults,
        audit=audit,
    )
    detail = str(profile["detail_level"])
    if detail in {"balanced", "audit"}:
        for key in ("ocr_text", "ocr_confidence", "tags"):
            if key in item:
                result[key] = _bounded_value(
                    item[key],
                    path=f"{path}.{key}",
                    profile=profile,
                    audit=audit,
                )
        visuals = _project_image_series(
            item.get("image_series"),
            path=f"{path}.image_series",
            profile=profile,
            audit=audit,
        )
        if visuals:
            result["visuals"] = visuals
    if detail == "audit" and isinstance(item.get("properties"), Mapping):
        result["properties"] = _bounded_value(
            item["properties"],
            path=f"{path}.properties",
            profile=profile,
            audit=audit,
        )
    if item.get("description_llm_prompt"):
        audit.omitted_sections.setdefault(
            "gui_elements.description_llm_prompt",
            "untrusted_generated_prompt_not_agent_data",
        )
    return _drop_empty(result)


def _project_feature(
    item: Mapping[str, Any],
    *,
    path: str,
    profile: Mapping[str, Any],
    geometry_defaults: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> dict[str, Any]:
    keys = (
        "id",
        "display_id",
        "authoring_selector_mode",
        "owner_element_id",
        "name",
        "label",
        "kind",
        "feature_kind",
        "type",
        "type_id",
        "description_human",
        "target_point",
        "target_offset",
        "summary",
        "tags",
        "color",
        "colors",
        "status",
    )
    result = _project_generic_entity(
        item,
        path=path,
        keys=keys,
        profile=profile,
        geometry_defaults=geometry_defaults,
        audit=audit,
    )
    if str(profile["detail_level"]) == "audit":
        for key in ("parameters", "properties", "outputs"):
            if key in item:
                result[key] = _bounded_value(
                    item[key],
                    path=f"{path}.{key}",
                    profile=profile,
                    audit=audit,
                )
    return _drop_empty(result)


def _project_generic_entity(
    item: Mapping[str, Any],
    *,
    path: str,
    keys: Iterable[str],
    profile: Mapping[str, Any],
    geometry_defaults: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in keys:
        if key in {"geometry", "bounding_box", "bbox"}:
            continue
        if key in item:
            result[key] = _bounded_value(
                item[key],
                path=f"{path}.{key}",
                profile=profile,
                audit=audit,
            )
    if bool(profile["include_geometry"]):
        geometry = _compact_geometry(
            item.get("geometry"),
            fallback=(
                item.get("bounding_box")
                if item.get("bounding_box") not in (None, "", [], {})
                else item.get("bbox")
            ),
            defaults=geometry_defaults,
            path=f"{path}.geometry",
            profile=profile,
            audit=audit,
        )
        if geometry:
            result["geometry"] = geometry
    elif item.get("geometry") or item.get("bounding_box") or item.get("bbox"):
        audit.omitted_sections.setdefault("geometry", "disabled_by_profile")
    return _drop_empty(result)


def _compact_geometry(
    value: object,
    *,
    fallback: object,
    defaults: Mapping[str, Any],
    path: str,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> Any:
    if isinstance(value, Mapping):
        keep = (
            "type",
            "space",
            "bbox",
            "x1",
            "y1",
            "x2",
            "y2",
            "width",
            "height",
            "points",
            "vertices",
            "segments",
            "closed",
            "geometry_revision",
            "source",
            "revision",
        )
        result = {
            key: _bounded_value(
                value[key],
                path=f"{path}.{key}",
                profile=profile,
                audit=audit,
            )
            for key in keep
            if key in value
        }
        for key in ("space", "origin", "units"):
            if value.get(key) not in (None, "") and value.get(key) != defaults.get(key):
                result[key] = value[key]
        return _drop_empty(result)
    if fallback not in (None, "", [], {}):
        return _bounded_value(
            fallback,
            path=f"{path}.bbox",
            profile=profile,
            audit=audit,
        )
    return None


def _project_image_series(
    value: object,
    *,
    path: str,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    entries = [item for item in _sequence(value) if isinstance(item, Mapping)]
    for index, entry in enumerate(entries[:MAX_NESTED_ITEMS]):
        item: dict[str, Any] = {}
        for key in (
            "id",
            "entry_id",
            "sequence_index",
            "annotation",
            "region_id",
            "cv_run_id",
            "output_kind",
        ):
            if key in entry:
                item[key] = _bounded_value(
                    entry[key],
                    path=f"{path}[{index}].{key}",
                    profile=profile,
                    audit=audit,
                )
        refs = sorted(set(_resource_refs_from_value(entry)))
        if refs:
            item["resource_refs"] = refs
        if item:
            result.append(item)
    if len(entries) > MAX_NESTED_ITEMS:
        audit.truncate(path)
    return result


def _project_source_images(
    value: object,
    *,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    source_items = _sequence(value)
    for index, item in enumerate(source_items[:MAX_NESTED_ITEMS]):
        if not isinstance(item, Mapping):
            continue
        compact: dict[str, Any] = {}
        for key in (
            "id",
            "role",
            "is_primary",
            "sha256",
            "sha256_bytes",
            "size_px",
            "used_by",
        ):
            if key in item:
                compact[key] = _bounded_value(
                    item[key],
                    path=f"source_images[{index}].{key}",
                    profile=profile,
                    audit=audit,
                )
        for key in ("artifact_ref", "ref"):
            if key not in item:
                continue
            safe_ref = _safe_resource_ref(item[key])
            if safe_ref:
                compact[key] = safe_ref
            else:
                audit.removed_absolute_paths += 1
        if compact:
            result.append(compact)
    if len(source_items) > MAX_NESTED_ITEMS:
        audit.truncate("source_images")
    return result
