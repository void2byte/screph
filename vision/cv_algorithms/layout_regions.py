"""Declarative regions whose boundaries come from observed layout geometry."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import unicodedata


MAX_RULE_BYTES = 32768
MAX_CANDIDATES = 3000
_SIDES = ("left", "right", "top", "bottom")
_RANGES = ("width", "height", "center_x", "center_y")


def layout_rules_definitions():
    ratio = {"type": "number", "minimum": 0, "maximum": 1}
    anchor = {"type": "object", "additionalProperties": False, "required": ["text", "relation"],
              "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 120},
                             "relation": {"enum": ["above", "below", "left_of", "right_of", "contains"]},
                             **{axis + suffix: ratio for axis in ("center_x", "center_y") for suffix in ("_min", "_max")}}}
    candidate = {"type": "object", "additionalProperties": False,
                 "required": ["kind", "edge", "selection"], "properties": {
                     "kind": {"const": "candidate"}, "edge": {"enum": ["min", "max", "center"]},
                     "selection": {"enum": ["unique", "min", "max", "nearest_anchor"]},
                     "role": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
                     "orientation": {"enum": ["horizontal", "vertical"]}, "score_min": ratio,
                     "anchor": anchor,
                     **{axis + suffix: ratio for axis in _RANGES for suffix in ("_min", "_max")}}}
    boundary = {"oneOf": [{"type": "object", "additionalProperties": False,
                           "required": ["kind"], "properties": {"kind": {"const": "frame_edge"}}},
                          {"$ref": "#/$defs/layout_candidate"}]}
    region = {"type": "object", "additionalProperties": False, "required": ["name", "boundaries"],
              "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 160},
                             "boundaries": {"type": "object", "additionalProperties": False,
                                            "required": list(_SIDES), "properties": {side: {"$ref": "#/$defs/layout_boundary"} for side in _SIDES}}}}
    rules = {"type": "object", "additionalProperties": False, "required": ["version", "regions"],
            "properties": {"version": {"const": 1}, "regions": {"type": "array", "minItems": 1,
                                                                      "maxItems": 16, "items": {"$ref": "#/$defs/layout_region"}}}}
    return {"layout_rules": rules, "layout_region": region, "layout_boundary": boundary, "layout_candidate": candidate}


def layout_rules_schema():
    return {"$defs": layout_rules_definitions(), "$ref": "#/$defs/layout_rules"}


def validate_layout_rules(rules):
    from jsonschema import Draft202012Validator
    encoded = json.dumps(rules, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
    if len(encoded.encode("utf-8")) > MAX_RULE_BYTES:
        raise ValueError("Layout rules exceed 32 KiB")
    errors = sorted(Draft202012Validator(layout_rules_schema()).iter_errors(rules), key=lambda error: str(error.path))
    if errors:
        raise ValueError("Invalid layout rules at " + "/".join(map(str, errors[0].path)) + ": " + errors[0].message[:240])
    names = [region["name"].strip() for region in rules["regions"]]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError("Layout region names must be nonempty and unique")
    for region in rules["regions"]:
        selectors = list(region["boundaries"].values())
        if not any(selector["kind"] == "candidate" for selector in selectors):
            raise ValueError("Each layout region requires an observed candidate boundary")
        for selector in selectors:
            if selector["kind"] != "candidate":
                continue
            if selector["selection"] == "nearest_anchor" and "anchor" not in selector:
                raise ValueError("nearest_anchor requires an anchor")
            if "anchor" in selector and not _text(selector["anchor"]["text"]):
                raise ValueError("Layout anchor text must be nonempty")
            for target in (selector, selector.get("anchor", {})):
                for axis in _RANGES:
                    if target.get(axis + "_min", 0) > target.get(axis + "_max", 1):
                        raise ValueError("Layout selector minimum exceeds maximum")
    return deepcopy(rules), hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _rows(candidates, width, height, *, prefix):
    if candidates is None:
        return []
    if not isinstance(candidates, (list, tuple)) or len(candidates) > MAX_CANDIDATES:
        raise ValueError("Layout candidates must be a bounded list")
    rows = []
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict) or raw.get("bbox_format", "xyxy") != "xyxy":
            raise ValueError("Layout candidate requires an xyxy bbox")
        if "coordinate_space" in raw and raw["coordinate_space"] != "current_px":
            raise ValueError("Layout candidate requires current_px coordinate space")
        box = raw.get("bbox")
        if not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(v) not in {int, float} for v in box):
            raise ValueError("Layout candidate bbox requires four finite numbers")
        x1, y1, x2, y2 = map(float, box)
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)) or not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            raise ValueError("Layout candidate bbox is outside current image space")
        score = float(raw.get("score", raw.get("confidence", 1)))
        if not math.isfinite(score) or score < 0:
            raise ValueError("Layout candidate score is invalid")
        rows.append({"id": str(raw.get("id") or f"{prefix}:{index}")[:160], "bbox": (x1, y1, x2, y2),
                     "score": score, "role": str(raw.get("role") or raw.get("label") or ""),
                     "orientation": str(raw.get("orientation") or ""), "text": _text(raw.get("text")),
                     "source": str(raw.get("source") or ""),
                     "width": (x2-x1)/width, "height": (y2-y1)/height,
                     "center_x": (x1+x2)/(2*width), "center_y": (y1+y2)/(2*height)})
    return rows


def _in_ranges(row, selector):
    return all(selector.get(axis + "_min", 0) <= row[axis] <= selector.get(axis + "_max", 1) for axis in _RANGES)


def _relation(box, anchor, relation):
    x1, y1, x2, y2 = box
    a1, b1, a2, b2 = anchor
    return {"above": y2 <= b1, "below": y1 >= b2, "left_of": x2 <= a1,
            "right_of": x1 >= a2, "contains": x1 <= a1 and y1 <= b1 and x2 >= a2 and y2 >= b2}[relation]


def _boundary(side, selector, rows, anchors, width, height):
    if selector["kind"] == "frame_edge":
        return {"coordinate": {"left": 0., "right": float(width), "top": 0., "bottom": float(height)}[side],
                "candidate_ids": [], "kind": "frame_edge"}, None
    anchor = None
    if "anchor" in selector:
        definition = selector["anchor"]
        matches = [row for row in anchors if row["text"] == _text(definition["text"]) and _in_ranges(row, definition)]
        geometries = {row["bbox"] for row in matches}
        if len(geometries) != 1:
            return None, {"code": "anchor_missing" if not geometries else "anchor_ambiguous", "match_count": len(geometries)}
        anchor = matches[0]
    filtered = [row for row in rows
                if row["role"] != "text" and row["source"] != "text_anchor_region"
                and ("role" not in selector or row["role"] == selector["role"])
                and ("orientation" not in selector or row["orientation"] == selector["orientation"])
                and row["score"] >= selector.get("score_min", 0) and _in_ranges(row, selector)
                and (anchor is None or _relation(row["bbox"], anchor["bbox"], selector["anchor"]["relation"]))]
    axis = 0 if side in {"left", "right"} else 1
    def coordinate(row):
        box = row["bbox"]
        return box[axis] if selector["edge"] == "min" else box[axis+2] if selector["edge"] == "max" else (box[axis]+box[axis+2])/2
    # A boundary is a coordinate, not an incidental candidate ordering. Equal
    # edge coordinates represent one boundary and retain all contributing IDs.
    positions = sorted({coordinate(row) for row in filtered})
    if not positions:
        return None, {"code": "boundary_missing", "match_count": 0}
    selection = selector["selection"]
    if selection == "unique" and len(positions) != 1:
        return None, {"code": "boundary_ambiguous", "match_count": len(positions)}
    if selection == "nearest_anchor":
        target = (anchor["bbox"][axis]+anchor["bbox"][axis+2])/2
        distance = min(abs(value-target) for value in positions)
        closest = [value for value in positions if abs(abs(value-target)-distance) <= 1e-6]
        if len(closest) != 1:
            return None, {"code": "boundary_ambiguous", "match_count": len(closest)}
        chosen = closest[0]
    else:
        chosen = positions[-1] if selection == "max" else positions[0]
    ids = sorted({row["id"] for row in filtered if coordinate(row) == chosen})
    return {"coordinate": chosen, "candidate_ids": ids[:16], "candidate_count": len(ids), "kind": "candidate",
            "anchor_ids": sorted({row["id"] for row in anchors if anchor is not None and row["bbox"] == anchor["bbox"] and row["text"] == anchor["text"]})[:16]}, None


def build_layout_regions(image_shape, candidates, rules, *, anchors=None):
    """Return current_px xyxy detections plus bounded per-region diagnostics."""
    rules, digest = validate_layout_rules(rules)
    height, width = image_shape[:2]
    if type(width) is not int or type(height) is not int or min(width, height) <= 0:
        raise ValueError("Layout image dimensions must be positive integers")
    rows = _rows(candidates, width, height, prefix="element")
    anchor_rows = rows + _rows(anchors, width, height, prefix="anchor")
    detections, diagnostics = [], []
    for index, region in enumerate(rules["regions"]):
        boundaries, issues = {}, []
        for side in _SIDES:
            value, issue = _boundary(side, region["boundaries"][side], rows, anchor_rows, width, height)
            if issue:
                issues.append({"side": side, **issue})
            else:
                boundaries[side] = value
        if issues:
            diagnostics.append({"name": region["name"], "status": "no_match", "issues": issues, "boundaries": boundaries})
            continue
        box = [boundaries[side]["coordinate"] for side in _SIDES]
        if not (box[0] < box[1] and box[2] < box[3]):
            diagnostics.append({"name": region["name"], "status": "no_match", "issues": [{"code": "boundary_order_invalid"}], "boundaries": boundaries})
            continue
        bbox = [box[0], box[2], box[1], box[3]]
        detections.append({"id": f"layout_region:{index}", "name": region["name"], "label": region["name"],
                           "role": "layout_region", "source": "layout_regions", "bbox": bbox,
                           "bbox_format": "xyxy", "coordinate_space": "current_px", "score": 1.,
                           "layout_region": {"rules_sha256": digest, "rule_index": index, "boundaries": boundaries}})
        diagnostics.append({"name": region["name"], "status": "matched", "boundaries": boundaries})
    return detections, diagnostics, digest
