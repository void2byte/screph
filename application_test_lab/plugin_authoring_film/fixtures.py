"""Deterministic input and independent checks, never a generated CV output."""
from __future__ import annotations

from hashlib import sha256
from dataclasses import asdict
import json
from pathlib import Path

import cv2
import numpy as np

from .fixture_scene import WIDTH, HEIGHT, independent_geometry, scene_provenance, source_pixels

VALUE_MIN = 185
SIZE_MIN, SIZE_MAX = 100, 360
EXPECTED_BASELINE_COUNT, EXPECTED_SELECTED_COUNT = 6, 2
# Alpha edges include antialiasing and dark grain. At source resolution, allow
# 5% area disagreement, at most 3 px exterior edge spill and 0.5% interior loss.
MIN_GEOMETRY_IOU, EDGE_TOLERANCE_PX, MAX_INTERIOR_LOSS = .95, 3, .005


def required_parameters():
    """Task requirements only; no plugin implementation or expected objects."""
    values = {"hsv_mask": {"h_min": 5, "h_max": 40, "s_min": 10, "s_max": 145,
        "v_min": VALUE_MIN, "v_max": 255, "open_k": 3, "close_k": 3,
        "erode_k": 0, "dilate_k": 0, "contour_area_min": 0.0,
        "contour_area_max": 999999.0, "contour_circ_min": 0.0, "output_mode": ["binary"]}}
    values["extract_contours"] = {"area_min": 0, "area_max": 999999, "circularity_min": 0.0}
    return values


def authoring_schema_preflight(requirements=None):
    """Offline effective industrial catalog, exactly as CVAuthoringService uses.

    Reject unknown keys BEFORE normalization, which deliberately drops them.
    This inspects no live panel, invokes no CV computation and calls no model.
    """
    from screen_selector.cv.methods.core.registry import get_pipeline_methods
    from screen_selector.cv.methods.core.param_normalization import normalize_params_against_schema
    requirements = required_parameters() if requirements is None else requirements
    methods = {method.step_type: method for method in get_pipeline_methods(cv_mode="industrial")}
    checks = []
    for step_type, required in requirements.items():
        if step_type not in methods:
            raise ValueError("Required industrial operation is unavailable: " + step_type)
        method = methods[step_type]
        schema = method.get_params_schema(None)
        names = {param.name for param in schema}
        unknown = set(required) - names
        if unknown:
            raise ValueError("Task requests unsupported industrial parameters: " + step_type + ":" + ",".join(sorted(unknown)))
        normalized = normalize_params_against_schema(schema, required)
        if normalized != required:
            raise ValueError("Task values are not canonical industrial schema values: " + step_type)
        checks.append({"step_type": step_type, "implementation": type(method).__module__ + "." + type(method).__name__,
                       "parameters": [asdict(param) for param in schema], "required": required})
    encoded = json.dumps(checks, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return {"format": "screph.plugin-film.offline-schema-preflight.v1", "cv_mode": "industrial",
            "catalog_sha256": sha256(encoded).hexdigest(), "checks": checks,
            "model_requests": 0, "cv_executed": False}


def image():
    return source_pixels()


def digest(array):
    return sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def write_input(output):
    path = Path(output) / "planar-training-input.png"
    pixels = image()
    if not cv2.imwrite(str(path), pixels):
        raise OSError("Cannot save deterministic training input")
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "pixels_sha256": digest(pixels), "width": WIDTH, "height": HEIGHT,
            "scene": scene_provenance(),
            "description": "Synthetic teaching input: textured wooden stocks and small scraps on a table"}


def verify_result(mask, contours):
    if not isinstance(mask, np.ndarray) or mask.dtype != np.uint8 or mask.shape != (HEIGHT, WIDTH):
        raise AssertionError("CV did not return the full-size uint8 mask")
    if not np.isin(mask, (0, 255)).all():
        raise AssertionError("CV mask must be binary")
    truth = independent_geometry()
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    expected_count = EXPECTED_BASELINE_COUNT
    if count - 1 != expected_count or len(contours) != expected_count:
        raise AssertionError("Actual CV result does not match independently annotated material: "
                             f"expected {expected_count} objects, got {count - 1} components/{len(contours)} contours")
    contour_masks = []
    for contour in contours:
        contour_mask = np.zeros(mask.shape, np.uint8)
        cv2.drawContours(contour_mask, [np.asarray(contour)], -1, 255, cv2.FILLED)
        contour_masks.append(contour_mask > 0)
    remaining_components, remaining_contours = set(range(1, count)), set(range(len(contours)))
    matches = []
    kernel = np.ones((EDGE_TOLERANCE_PX * 2 + 1,) * 2, np.uint8)
    def iou(actual, expected):
        return float(np.count_nonzero(actual & expected) / np.count_nonzero(actual | expected))
    for index, expected in enumerate(truth):
        expected_bool = expected > 0
        component = max(remaining_components, key=lambda label: iou(labels == label, expected_bool))
        contour = max(remaining_contours, key=lambda item: iou(contour_masks[item], expected_bool))
        actual = labels == component
        mask_iou, contour_iou = iou(actual, expected_bool), iou(contour_masks[contour], expected_bool)
        outside = int(np.count_nonzero(actual & (cv2.dilate(expected, kernel) == 0)))
        interior = cv2.erode(expected, kernel) > 0
        interior_loss = float(np.count_nonzero(interior & ~actual) / max(1, np.count_nonzero(interior)))
        if min(mask_iou, contour_iou) < MIN_GEOMETRY_IOU or outside or interior_loss > MAX_INTERIOR_LOSS:
            raise AssertionError("Actual CV geometry differs from independently annotated material: "
                                 f"object {index}, IoU {mask_iou:.4f}/{contour_iou:.4f}, "
                                 f"exterior spill {outside}, interior loss {interior_loss:.4f}")
        remaining_components.remove(component)
        remaining_contours.remove(contour)
        matches.append({"object_id": scene_provenance()["objects"][index]["id"],
                        "mask_iou": mask_iou, "contour_iou": contour_iou,
                        "exterior_spill_px": outside, "interior_loss_fraction": interior_loss})
    actual = sorted(tuple(map(int, cv2.boundingRect(np.asarray(c)))) for c in contours)
    return {"component_count": count - 1,
            "contour_count": len(actual), "bounding_boxes": actual,
            "component_areas_px": sorted(map(int, stats[1:, cv2.CC_STAT_AREA])),
            "mask_sha256": digest(mask), "stocks_preserved": True,
            "independent_alpha_geometry": matches,
            "geometry_tolerances": {"min_iou": MIN_GEOMETRY_IOU, "edge_px": EDGE_TOLERANCE_PX,
                                    "max_interior_loss_fraction": MAX_INTERIOR_LOSS}}


def snapshot_sources(root, output, version):
    """Immutable evidence copies; these are never loaded as a plugin."""
    root, output = Path(root), Path(output) / version
    output.mkdir(parents=True, exist_ok=False)
    paths = [root / "screph-plugin.json", *(root / "plugin_src").rglob("*.py")]
    paths += [p for p in (root / "AUTHORING_REPORT.md", root / "UI_TASK.md") if p.is_file()]
    files = {}
    for path in sorted(paths):
        relative = path.relative_to(root)
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Plugin evidence contains an external source link")
        raw = path.read_bytes()
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        files[relative.as_posix()] = {"sha256": sha256(raw).hexdigest(), "bytes": len(raw), "copy": str(target)}
    tree = {p: v["sha256"] for p, v in files.items() if p.startswith("plugin_src/")}
    return {"version": version, "files": files, "source_tree_sha256": sha256(
        json.dumps(tree, sort_keys=True).encode()).hexdigest()}
