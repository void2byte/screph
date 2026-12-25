"""Serialization: feature projection."""

from __future__ import annotations

from typing import Any, Dict

from screen_selector.selector.domain.image_coordinates import (
    transform_bbox_between_spaces,
    transform_xy_between_spaces,
)

from .contracts import _FEATURE_COORDINATE_SPACE_ALIASES
from .feature_assets import normalize_pattern_contract


def _copy_present(source: Dict[str, Any], keys: list[str]) -> Dict[str, Any]:
    return {key: source[key] for key in keys if key in source}


def _feature_output_profile_dict(
    output_profile: Dict[str, Any] | None,
) -> Dict[str, Any]:
    profile = dict(output_profile or {})
    mode = str(profile.get("mode") or "full").strip().lower() or "full"
    if mode not in {"compact", "full", "automation", "llm", "debug"}:
        mode = "full"
    coordinate_space = _FEATURE_COORDINATE_SPACE_ALIASES.get(
        str(profile.get("coordinate_space") or "").strip().lower(),
        "screenshot_raw_px",
    )
    raw_color_formats = profile.get(
        "include_color_formats",
        profile.get("include_color_spaces"),
    )
    if isinstance(raw_color_formats, str):
        raw_color_formats = [raw_color_formats]
    color_formats = [
        candidate
        for candidate in ("rgb", "hex", "hsv")
        if any(
            str(item or "").strip().lower() == candidate
            for item in list(raw_color_formats or [])
        )
    ]
    if not color_formats:
        color_formats = ["rgb", "hex", "hsv"]
    return {
        "mode": mode,
        "coordinate_space": coordinate_space,
        "include_color_formats": color_formats,
        "include_assets": bool(profile.get("include_assets", True)),
        "include_summary": bool(profile.get("include_summary", True)),
        "include_owner_links": bool(profile.get("include_owner_links", True)),
        "include_debug": bool(profile.get("include_debug", False)),
    }


def _feature_llm_geometry(data: Dict[str, Any]) -> Dict[str, Any]:
    geometry = dict(data.get("geometry") or {})
    bbox = dict(geometry.get("bbox") or {})
    geometry_type = str(geometry.get("type") or "").strip()
    points = geometry.get("points")
    point = data.get("point")
    target = data.get("target_point")
    result: Dict[str, Any] = {}
    if geometry_type:
        result["type"] = geometry_type
    if bbox:
        result["bbox"] = bbox
    if isinstance(points, list) and points:
        result["points"] = points
    if isinstance(point, dict):
        result["point"] = point
    if isinstance(target, dict):
        result["target_point"] = target
    return result


def _project_color_dict(
    payload: Dict[str, Any] | None,
    color_formats: list[str],
) -> Dict[str, Any]:
    color = dict(payload or {})
    projected = {key: color[key] for key in color_formats if key in color}
    return projected


def _apply_coordinate_space_to_point(
    payload: Dict[str, Any] | None,
    coordinate_space: str,
    capture_context: Dict[str, Any] | None,
) -> Dict[str, Any]:
    point = dict(payload or {})
    if not point:
        return point
    source_space = _FEATURE_COORDINATE_SPACE_ALIASES.get(
        str(point.get("space") or "").strip().lower(),
        "screenshot_raw_px",
    )
    x, y = _transform_xy(
        int(point.get("x", 0) or 0),
        int(point.get("y", 0) or 0),
        source_space=source_space,
        target_space=coordinate_space,
        capture_context=capture_context,
    )
    point["x"] = x
    point["y"] = y
    point["space"] = coordinate_space
    point["units"] = "px"
    point["origin"] = "top_left"
    return point


def _apply_coordinate_space_projection(
    projected: Dict[str, Any],
    coordinate_space: str,
    capture_context: Dict[str, Any] | None,
) -> None:
    if "point" in projected and isinstance(projected.get("point"), dict):
        projected["point"] = _apply_coordinate_space_to_point(
            projected.get("point"),
            coordinate_space,
            capture_context,
        )
    if "target_point" in projected and isinstance(projected.get("target_point"), dict):
        projected["target_point"] = _apply_coordinate_space_to_point(
            projected.get("target_point"),
            coordinate_space,
            capture_context,
        )
    if "geometry" in projected and isinstance(projected.get("geometry"), dict):
        projected["geometry"] = _apply_coordinate_space_to_geometry(
            projected.get("geometry"),
            coordinate_space,
            capture_context,
        )
    if "grid" in projected and isinstance(projected.get("grid"), dict):
        projected["grid"] = _apply_coordinate_space_to_grid(
            projected.get("grid"),
            coordinate_space,
            capture_context,
        )
    if "diff" in projected and isinstance(projected.get("diff"), dict):
        projected["diff"] = _apply_coordinate_space_to_diff(
            projected.get("diff"),
            coordinate_space,
            capture_context,
        )
    if any(
        key in projected
        for key in ("geometry", "point", "target_point", "grid", "diff")
    ):
        projected["coordinate_space"] = coordinate_space
        projected["coordinate_units"] = "px"
        projected["coordinate_origin"] = "top_left"


def _apply_coordinate_space_to_geometry(
    payload: Dict[str, Any] | None,
    coordinate_space: str,
    capture_context: Dict[str, Any] | None,
) -> Dict[str, Any]:
    geometry = dict(payload or {})
    bbox = geometry.get("bbox")
    if isinstance(bbox, dict):
        geometry["bbox"] = _transform_bbox(
            bbox,
            target_space=coordinate_space,
            capture_context=capture_context,
        )
    geometry["space"] = coordinate_space
    geometry["units"] = "px"
    geometry["origin"] = "top_left"
    points = []
    for raw in list(geometry.get("points") or []):
        try:
            x, y = raw
            tx, ty = _transform_xy(
                int(round(float(x))),
                int(round(float(y))),
                source_space="screenshot_raw_px",
                target_space=coordinate_space,
                capture_context=capture_context,
            )
            points.append([tx, ty])
        except Exception:
            continue
    if points:
        geometry["points"] = points
    return geometry


def _apply_coordinate_space_to_grid(
    payload: Dict[str, Any] | None,
    coordinate_space: str,
    capture_context: Dict[str, Any] | None,
) -> Dict[str, Any]:
    grid = dict(payload or {})
    cells = []
    for raw_cell in list(grid.get("cells") or []):
        if not isinstance(raw_cell, dict):
            cells.append(raw_cell)
            continue
        cell = dict(raw_cell)
        center = cell.get("center")
        if isinstance(center, dict):
            x, y = _transform_xy(
                int(center.get("x", 0) or 0),
                int(center.get("y", 0) or 0),
                source_space="screenshot_raw_px",
                target_space=coordinate_space,
                capture_context=capture_context,
            )
            cell["center"] = {"x": x, "y": y}
        cells.append(cell)
    grid["cells"] = cells
    return grid


def _apply_coordinate_space_to_diff(
    payload: Dict[str, Any] | None,
    coordinate_space: str,
    capture_context: Dict[str, Any] | None,
) -> Dict[str, Any]:
    diff = dict(payload or {})
    for key in ("base_bbox", "compare_bbox"):
        bbox = diff.get(key)
        if isinstance(bbox, dict):
            diff[key] = _transform_bbox(
                bbox,
                target_space=coordinate_space,
                capture_context=capture_context,
            )
    return diff


def _transform_bbox(
    payload: Dict[str, Any],
    *,
    target_space: str,
    capture_context: Dict[str, Any] | None,
) -> Dict[str, int]:
    return transform_bbox_between_spaces(
        payload,
        source_space="screenshot_raw_px",
        target_space=target_space,
        capture_context=capture_context,
    )


def _transform_xy(
    x: int,
    y: int,
    *,
    source_space: str,
    target_space: str,
    capture_context: Dict[str, Any] | None,
) -> tuple[int, int]:
    return transform_xy_between_spaces(
        x,
        y,
        source_space=source_space,
        target_space=target_space,
        capture_context=capture_context,
    )


def _apply_color_format_projection(
    projected: Dict[str, Any],
    color_formats: list[str],
) -> None:
    if "color" in projected and isinstance(projected.get("color"), dict):
        color = _project_color_dict(projected.get("color"), color_formats)
        if color:
            projected["color"] = color
        else:
            projected.pop("color", None)

    summary = projected.get("summary")
    if isinstance(summary, dict):
        summary = dict(summary)
        if "rgb" not in color_formats:
            summary.pop("mean_rgb", None)
        if "hex" not in color_formats:
            summary.pop("dominant_hex", None)
        if summary:
            projected["summary"] = summary
        else:
            projected.pop("summary", None)

    grid = projected.get("grid")
    if isinstance(grid, dict):
        grid_payload = dict(grid)
        cells = []
        for raw_cell in list(grid_payload.get("cells") or []):
            if not isinstance(raw_cell, dict):
                cells.append(raw_cell)
                continue
            cell = dict(raw_cell)
            if "rgb" not in color_formats:
                cell.pop("rgb", None)
            if "hex" not in color_formats:
                cell.pop("hex", None)
            if "hsv" not in color_formats:
                cell.pop("hsv", None)
            cells.append(cell)
        grid_payload["cells"] = cells
        projected["grid"] = grid_payload


def project_image_primitive_feature_dict(
    data: Dict[str, Any],
    output_profile: Dict[str, Any] | None,
    capture_context: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Return the save-profile projection for one primitive image feature."""

    profile = _feature_output_profile_dict(output_profile)
    mode = profile["mode"]
    coordinate_space = profile["coordinate_space"]
    color_formats = list(profile["include_color_formats"])
    if mode == "compact":
        projected = _copy_present(
            data,
            [
                "id",
                "display_id",
                "authoring_selector_mode",
                "kind",
                "name",
                "description_human",
                "geometry",
                "point",
                "color",
                "diff",
                "base_feature_id",
                "compare_feature_id",
                "assets",
                "source",
                "target_point",
                "target_offset",
            ],
        )
    elif mode == "automation":
        projected = _copy_present(
            data,
            [
                "id",
                "display_id",
                "authoring_selector_mode",
                "kind",
                "name",
                "description_human",
                "geometry",
                "point",
                "color",
                "pattern",
                "grid",
                "diff",
                "base_feature_id",
                "compare_feature_id",
                "target_point",
                "target_offset",
                "assets",
                "source",
                "owner_element_id",
            ],
        )
    elif mode == "llm":
        projected = _copy_present(
            data,
            [
                "id",
                "display_id",
                "authoring_selector_mode",
                "kind",
                "name",
                "tags",
            ],
        )
        if data.get("description_human"):
            projected["description"] = data["description_human"]
        geometry = _feature_llm_geometry(data)
        if geometry:
            projected["geometry"] = geometry
        color = dict(data.get("color") or {})
        if color:
            projected["color"] = _copy_present(color, ["hex", "rgb", "hsv"])
        for key in (
            "target_offset",
            "assets",
        ):
            if key in data:
                projected[key] = data[key]
        for key in ("base_feature_id", "compare_feature_id", "diff"):
            if key in data:
                projected[key] = data[key]
        if data.get("summary"):
            projected["summary"] = data["summary"]
        properties = dict(data.get("properties") or {})
        description = properties.get("description") or properties.get("note")
        if description and "description" not in projected:
            projected["description"] = description
    else:
        projected = dict(data)
        if mode == "debug":
            projected["projection"] = {"mode": "debug"}

    if "pattern" in projected:
        projected["pattern"] = normalize_pattern_contract(
            projected.get("pattern") or {}
        )

    _apply_coordinate_space_projection(projected, coordinate_space, capture_context)
    _apply_color_format_projection(projected, color_formats)

    if not profile["include_assets"]:
        for key in ("assets",):
            projected.pop(key, None)
    if not profile["include_summary"]:
        projected.pop("summary", None)
    if not profile["include_owner_links"]:
        projected.pop("owner_element_id", None)
    if not profile["include_debug"]:
        projected.pop("projection", None)
    return projected
