"""Conservative, bounded estimates for interactive CV work; never runs methods."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Mapping

AUTO_BUDGET_MS = 180.0
AUTO_MEMORY_BYTES = 192 * 1024 * 1024
AUTO_MAX_PIXELS = 12_000_000


@dataclass(frozen=True, slots=True)
class CostStep:
    method: str
    params: Mapping


@dataclass(frozen=True, slots=True)
class CostEstimate:
    milliseconds: float
    working_bytes: int
    reason: str = ""

    @property
    def automatic(self) -> bool:
        return not self.reason


# Relative desktop CPU budgets, not promised completion times. Unknown and
# external/model/temporal methods deliberately have no automatic allowance.
_MS_PER_MEGAPIXEL = {
    "preprocess_grayscale": 12,
    "preprocess_brightness_contrast": 18,
    "preprocess_gamma": 18,
    "preprocess_gaussian_blur": 30,
    "preprocess_median_blur": 55,
    "preprocess_clahe": 65,
    "preprocess_resize": 30,
    "preprocess_crop_pad": 16,
    "preprocess_rotate": 50,
    "preprocess_deskew": 140,
    "apply_mask_to_image": 18,
    "invert_mask": 8,
    "morph": 40,
    "extract_contours": 95,
    "canny": 90,
    "hsv_mask": 35,
    "adaptive_threshold": 45,
    "connected_components": 95,
    "contours_detect": 95,
    "point_region_grow": 75,
    "before_after_diff": 70,
    "watershed": 280,
    "kmeans_mask": 1800,
    "grabcut": 1800,
    "superpixels": 800,
    "hough_lines": 240,
    "hough_circles": 600,
    "mser": 300,
    "shape_analyze": 180,
    "line_rect_layout": 260,
    "template_match": 450,
    "feature_match": 500,
    "align_to_reference": 1200,
    "align_reference_ecc": 1200,
    "visual_reid": 35,
    "roi_extract": 20,
    "normalize_lighting": 100,
    "threshold_mask": 40,
    "morphology": 40,
    "find_contours": 95,
    "filter_contours": 80,
    "reference_diff": 70,
    "measure_distance": 10,
    "measure_contour": 60,
    "measure_rotated_rect": 60,
    "measure_circle": 95,
    "measure_angle": 10,
    "check_tolerance": 10,
}
_EXPLICIT_METHODS = {
    "text_ocr",
    "omniparser",
    "yolo_seg",
    "mobile_sam",
    "fast_sam",
    "efficient_sam",
    "detect_objects",
    "segment_regions",
    "ui_layout_parser_local",
}


def _number(params: Mapping, key: str, default: float) -> float:
    value = float(params.get(key, default))
    if not math.isfinite(value):
        raise ValueError("non-finite cost parameter")
    return max(1.0, value)


def _factor(step: CostStep) -> float:
    p, method = step.params, step.method
    if method == "kmeans_mask":
        return _number(p, "k", 4) / 4
    if method in {"grabcut", "superpixels"}:
        default = 5 if method == "grabcut" else 10
        density = (
            max(1.0, (30 / _number(p, "region_size", 30)) ** 2)
            if method == "superpixels"
            else 1.0
        )
        return _number(p, "iterations", default) / default * density
    if method in {"align_to_reference", "align_reference_ecc"}:
        return _number(p, "max_iterations", 100) / 100
    if method == "template_match":
        return _number(p, "scale_steps", 1)
    if method == "feature_match":
        return _number(p, "max_features", 1000) / 1000
    if method in {
        "preprocess_median_blur",
        "preprocess_gaussian_blur",
        "morph",
        "morphology",
    }:
        kernel = _number(p, "kernel", 3)
        return max(1.0, (kernel / 3) ** 2) * _number(p, "iterations", 1)
    if method == "watershed":
        return (
            _number(p, "opening_iterations", 2) + _number(p, "background_iterations", 3)
        ) / 5
    return 1.0


def _output_size(step: CostStep, width: float, height: float) -> tuple[float, float]:
    p = step.params
    if step.method == "preprocess_resize":
        mode = p.get("mode", "scale")
        w, h = float(p.get("width", 0)), float(p.get("height", 0))
        scale = max(0.01, float(p.get("scale", 1)))
        if mode == "fit_width" and w > 0:
            return w, height * w / width
        if mode == "fit_height" and h > 0:
            return width * h / height, h
        if mode == "fit_box" and min(w, h) > 0:
            scale = min(w / width, h / height)
        elif mode == "exact":
            return max(1, w or width * scale), max(1, h or height * scale)
        return max(1, width * scale), max(1, height * scale)
    if step.method == "preprocess_rotate" and p.get("expand_canvas", True):
        # Expanded rotations may double area. Never assume a crop saves work.
        return width + height, width + height
    if step.method == "preprocess_crop_pad":
        horizontal = sum(max(0, -float(p.get(k, 0))) for k in ("left", "right"))
        vertical = sum(max(0, -float(p.get(k, 0))) for k in ("top", "bottom"))
        return width + horizontal, height + vertical
    return width, height


def estimate_cost(
    steps: tuple[CostStep, ...], width: int, height: int, *, graph: bool = False
) -> CostEstimate:
    """Bound pixel work, intermediate storage and parameter multipliers.

    Graph order need not be topological: every node is conservatively charged
    at the largest intermediate dimensions. Unconnected branches also count.
    """
    if min(width, height) <= 0 or not steps or len(steps) > 64:
        return CostEstimate(0, 0, "unknown")
    milliseconds = 8.0
    working = 0.0
    peak = float(width * height)
    w, h = float(width), float(height)
    try:
        if graph:
            for step in steps:
                out_w, out_h = _output_size(step, w, h)
                w, h = max(w, out_w), max(h, out_h)
        for step in steps:
            if step.method in _EXPLICIT_METHODS:
                return CostEstimate(milliseconds, int(working), "external")
            rate = _MS_PER_MEGAPIXEL.get(step.method)
            if rate is None:
                return CostEstimate(milliseconds, int(working), "unknown")
            out_w, out_h = (w, h) if graph else _output_size(step, w, h)
            pixels = max(w * h, out_w * out_h)
            if not math.isfinite(pixels) or pixels > AUTO_MAX_PIXELS:
                return CostEstimate(milliseconds, AUTO_MEMORY_BYTES + 1, "memory")
            peak = max(peak, pixels)
            milliseconds += 3 + pixels / 1_000_000 * rate * _factor(step)
            # Working arrays plus retained pipeline previews/graph outputs.
            working += pixels * 4
            w, h = out_w, out_h
        working += peak * 20
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return CostEstimate(0, 0, "unknown")
    reason = "memory" if working > AUTO_MEMORY_BYTES else ""
    if not reason and milliseconds > AUTO_BUDGET_MS:
        reason = "time"
    return CostEstimate(milliseconds, int(working), reason)


class CostObservations:
    """Session-local upper estimates; keep no images, results or project state."""

    def __init__(self, capacity: int = 96):
        self.capacity = capacity
        self._samples: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def record(self, key: str, pixels: int, duration_ms: float) -> None:
        if pixels <= 0 or duration_ms <= 0 or not math.isfinite(duration_ms):
            return
        previous = self._samples.pop(key, None)
        if previous is not None:
            duration_ms = max(duration_ms, previous[1] * max(1.0, pixels / previous[0]))
        self._samples[key] = (pixels, duration_ms)
        while len(self._samples) > self.capacity:
            self._samples.popitem(last=False)

    def adjust(self, key: str, pixels: int, estimate: CostEstimate) -> CostEstimate:
        sample = self._samples.get(key)
        if sample is None or estimate.reason in {"external", "unknown", "memory"}:
            return estimate
        # A small ROI must not hide fixed overhead observed on a larger one.
        duration = max(
            estimate.milliseconds, sample[1] * max(1.0, pixels / sample[0]) * 1.5
        )
        return CostEstimate(
            duration,
            estimate.working_bytes,
            "time" if duration > AUTO_BUDGET_MS else "",
        )


def request_cost_inputs(request) -> tuple[tuple[CostStep, ...], bool, str]:
    """Resolve the exact dispatch payload through the active finite catalog."""
    from screen_selector.cv.methods.core.registry import (
        get_method_descriptor,
        get_method_descriptor_by_step_type,
    )

    graph = bool(request.method_flow_json)
    if request.mode != "Pipeline":
        descriptor = get_method_descriptor(request.mode, cv_mode=request.cv_app_mode)
        steps = (
            CostStep(
                descriptor.step_type if descriptor else "",
                json.loads(request.params_json),
            ),
        )
    else:
        payload = json.loads(
            request.method_flow_json if graph else request.pipeline_json
        )
        steps_list = []
        for item in payload.get("nodes" if graph else "steps", ()):
            if not item.get("enabled", True):
                continue
            method = str(item.get("node_type" if graph else "type", ""))
            # These built-in graph terminals only forward their existing input.
            if graph and method in {
                "source_image",
                "source_point_prompt",
                "const_bool",
                "reroute_image",
                "reroute_mask",
                "reroute_contours",
                "if_image",
                "if_mask",
                "result_output",
                "preview_output",
            }:
                continue
            if graph and method in {"merge_image", "merge_mask"}:
                steps_list.append(CostStep("apply_mask_to_image", {}))
                continue
            descriptor = get_method_descriptor_by_step_type(
                method, cv_mode=request.cv_app_mode
            )
            steps_list.append(
                CostStep(
                    descriptor.step_type if descriptor else "", item.get("params", {})
                )
            )
        steps = tuple(steps_list)
    signature = {
        "steps": [(s.method, dict(s.params)) for s in steps],
        "graph": graph,
        "app_mode": request.cv_app_mode,
        "settings": request.settings_json,
    }
    key = hashlib.sha256(
        json.dumps(signature, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return steps, graph, key
