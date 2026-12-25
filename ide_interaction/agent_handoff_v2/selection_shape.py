"""Validation of Selector-owned Geometry V1 and bounded staged pixel identity."""
from __future__ import annotations

import math
from screen_selector.selector.domain.geometry import GeometryV1
from .errors import InvalidContractError


def validate_selection_geometry(value, coordinate):
    try:
        if type(value.get("geometry_revision")) is not int or type(value.get("closed")) is not bool:
            raise ValueError("Geometry revision and closed must have exact types")
        size = value.get("source", {}).get("size_px")
        if size is not None and (not isinstance(size, dict) or set(size) != {"w", "h"}
                                or any(type(n) is not int or not 0 < n <= 2**31 - 1 for n in size.values())):
            raise ValueError("Invalid Geometry source size")
        geometry = GeometryV1.from_payload(value)
        normalized = geometry.to_payload()
        if normalized != value:
            raise ValueError("Geometry must use the exact Geometry V1 contract")
        if any(normalized[key] != coordinate[key] for key in ("space", "units", "origin")):
            raise ValueError("Geometry and selection coordinate contracts differ")
        if geometry.geometry_revision > 2**31 - 1:
            raise ValueError("Geometry revision exceeds its bound")
        values = [*normalized["bbox"].values(), *(n for p in geometry.points for n in p)]
        if any(type(n) not in (int, float) or not math.isfinite(n) or abs(n) > 2**31 - 1 for n in values):
            raise ValueError("Geometry coordinates exceed their bounds")
        if len(geometry.source_revision.encode("utf-8")) > 512:
            raise ValueError("Geometry source revision exceeds its bound")
        return normalized
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise InvalidContractError(f"Invalid selection Geometry V1: {exc}") from exc


def validate_selection_pixels(visual):
    source = visual["source"]
    if not isinstance(source, dict) or set(source) != {"source_ref", "frame_ref", "source_sha256", "pixel_input"}:
        raise InvalidContractError("Invalid selection pixel source")
    if any(not isinstance(source[k], str) or len(source[k].encode("utf-8")) > 2048 for k in ("source_ref", "frame_ref", "source_sha256")):
        raise InvalidContractError("Selection source identity exceeds its bounds")
    token = source["pixel_input"]
    strings = {"layer", "presentation_id", "source_ref", "frame_ref", "material_kind", "pixel_format"}
    numbers = {"source_revision", "context_revision", "material_revision"}
    if not isinstance(token, dict) or (token and set(token) != strings | numbers):
        raise InvalidContractError("Invalid Canvas pixel input token")
    if token and (any(not isinstance(token[k], str) or len(token[k].encode("utf-8")) > 2048 for k in strings)
                  or any(type(token[k]) is not int or not 0 <= token[k] <= 2**53 - 1 for k in numbers)):
        raise InvalidContractError("Canvas pixel input token exceeds its bounds")
    roi = visual["roi_window_px"]
    if roi is not None and (not isinstance(roi, list) or len(roi) != 4
                           or any(type(n) is not int or not 0 <= n <= 2**31 - 1 for n in roi)
                           or roi[2] <= 0 or roi[3] <= 0):
        raise InvalidContractError("Invalid selection pixel window")
    if visual["availability"] == "attached" and roi is None:
        raise InvalidContractError("Attached evidence requires its source pixel window")
    if visual["mask_encoding"] != "alpha_geometry_v1":
        raise InvalidContractError("Selection evidence requires a Geometry V1 alpha mask")
