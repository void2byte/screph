"""Local training-region guidance; no model calls or qualification decisions."""
from __future__ import annotations

import math
from typing import Mapping
from .diagnostic_context import InvalidDiagnosticContext, diagnostic_summary


def calibration_guidance(context: Mapping) -> dict:
    accepted = [item for item in context.get("observations", ())
                if item.get("role") == "training" and item.get("quality")]
    cells = [0] * 9
    tilts, scales = [], []
    for item in accepted:
        q = item["quality"]
        x, y = float(q.get("center_x", .5)), float(q.get("center_y", .5))
        if not all(math.isfinite(v) for v in (x, y)):
            continue
        cells[min(2, max(0, int(y * 3))) * 3 + min(2, max(0, int(x * 3)))] += 1
        tilts.append(float(q.get("tilt", 0)))
        scales.append(float(q.get("coverage", 0)))
    # Prefer an unobserved edge over removing its only observation as an outlier.
    edge = min((0, 2, 6, 8, 1, 3, 5, 7), key=lambda i: cells[i])
    if not accepted:
        code = "show_target"
    elif cells[edge] == 0:
        code = f"move_target_cell_{edge}"
    elif max(tilts, default=0) - min(tilts, default=0) < .12:
        code = "tilt_target"
    elif max(scales, default=0) - min(scales, default=0) < .12:
        code = "change_target_distance"
    elif int(context.get("training_count", 0)) < 8:
        code = "collect_training"
    elif int(context.get("validation_count", 0)) < 3:
        code = "collect_independent_validation"
    else:
        code = "solve_then_validate"
    result = {"origin": "local_heuristic", "next_pose_code": code, "center_cells": cells,
            "accepted_views": len(accepted), "coverage_kind": "target_centers_proxy",
            "coverage_dataset_role": "training",
            "uncertainty": "not_estimated", "locks": dict(context.get("locks", {})),
            "comparison": {"models": ["pinhole_brown5", "opencv_fisheye4"],
                "same_training_dataset_required": True, "selection_split": "development",
                "new_independent_validation_required": True},
            "warnings": ["center_coverage_is_not_corner_coverage", "rms_is_not_metric_accuracy"]}
    raw_summary = context.get("diagnostics_summary")
    if raw_summary is None:
        return result
    try:
        summary = diagnostic_summary(raw_summary)
    except (InvalidDiagnosticContext, KeyError):
        result["warnings"].append("diagnostics_unavailable_or_invalid")
        return result
    region = summary.get("next_region", {})
    uncertainty = summary.get("conditional_uncertainty", {})
    if region.get("status") == "heuristic" and summary.get("training", {}).get("points", 0) > 0:
        result.update(origin="diagnostic_region_proxy", next_pose_code="move_diagnostic_region",
            diagnostic_region={key: region[key] for key in ("column", "row", "center_normalized")},
            recommendation_dataset_role="training", automatic_motion=False,
            diagnostic_qualification=region.get("qualification", "heuristic_not_uncertainty_optimization"))
        if uncertainty.get("status") == "ok":
            result.update(uncertainty="conditional_local_linear_model",
                          uncertainty_assumptions=uncertainty.get("assumptions", []))
            result["warnings"].extend(["conditional_model_assumptions_required", "no_systematic_error_estimate",
                                       "next_region_is_not_reachable_pose_optimization"])
    return result
