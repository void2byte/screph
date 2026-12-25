"""Finite diagnostic metadata projection; never forward vectors, images or paths."""
from __future__ import annotations

import math
from collections.abc import Mapping


class InvalidDiagnosticContext(ValueError):
    pass


def _number(value, maximum=1e12, *, integer=False, nullable=False):
    if nullable and value is None:
        return None
    if type(value) not in ((int,) if integer else (int, float)) or not 0 <= value <= maximum or not math.isfinite(value):
        raise InvalidDiagnosticContext("Invalid finite diagnostic number")
    return value


def _enum(value, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise InvalidDiagnosticContext("Invalid diagnostic identifier")
    return value


def _mapping(value):
    if not isinstance(value, Mapping):
        raise InvalidDiagnosticContext("Invalid diagnostic summary")
    return value


def diagnostic_summary(value):
    raw = _mapping(value)
    result = {}
    for partition in ("training", "held_out"):
        if partition not in raw:
            continue
        stats = _mapping(raw[partition])
        result[partition] = {"points": _number(stats["points"], 300 * 4096, integer=True)}
        for key in ("rms_px", "median_px", "p95_px", "max_px"):
            if key in stats:
                result[partition][key] = _number(stats[key], nullable=True)
    if "next_region" in raw:
        region = _mapping(raw["next_region"])
        projected = {"status": _enum(region["status"], {"heuristic", "unavailable"})}
        if projected["status"] == "heuristic":
            projected.update(column=_number(region["column"], 7, integer=True), row=_number(region["row"], 5, integer=True))
            center = region["center_normalized"]
            if not isinstance(center, (tuple, list)) or len(center) != 2:
                raise InvalidDiagnosticContext("Invalid diagnostic region")
            projected["center_normalized"] = [_number(v, 1) for v in center]
            if region.get("automatic_motion", False) is not False:
                raise InvalidDiagnosticContext("Diagnostic region cannot authorize motion")
            projected["automatic_motion"] = False
            for key in ("observed_p95_px", "conditional_standard_error_px_equivalent"):
                if key in region:
                    projected[key] = _number(region[key], nullable=True)
            if "view_count" in region:
                projected["view_count"] = _number(region["view_count"], 300, integer=True)
            if "qualification" in region:
                projected["qualification"] = _enum(region["qualification"], {"heuristic_not_uncertainty_optimization", "next_region_proxy_not_physical_pose_optimization"})
        result["next_region"] = projected
    if "conditional_uncertainty" in raw:
        uncertainty = _mapping(raw["conditional_uncertainty"])
        projected = {"status": _enum(uncertainty["status"], {"ok", "unavailable"}),
                     "qualification": _enum(uncertainty["qualification"], {"conditional_local_linear_model"})}
        reasons = {"no_training_observations", "rank_deficient_training_pose", "insufficient_residual_degrees_of_freedom",
                   "rank_deficient_or_ill_conditioned_intrinsics", "non_finite_projection_derivative", "numerical_estimation_failed"}
        if "reason" in uncertainty:
            projected["reason"] = _enum(uncertainty["reason"], reasons)
        if "assumptions" in uncertainty:
            assumptions = uncertainty["assumptions"]
            if not isinstance(assumptions, (tuple, list)) or len(assumptions) > 5:
                raise InvalidDiagnosticContext("Invalid diagnostic assumptions")
            projected["assumptions"] = [_enum(item, {"independent_isotropic_corner_noise", "exact_target_geometry", "correct_optical_model",
                                                   "local_linearization", "training_poses_are_fitted_nuisance_parameters"}) for item in assumptions]
        if "parameters" in uncertainty:
            parameters = uncertainty["parameters"]
            if not isinstance(parameters, (tuple, list)) or len(parameters) > 9:
                raise InvalidDiagnosticContext("Invalid diagnostic parameters")
            projected["parameters"] = [{"name": _enum(_mapping(item)["name"], {"fx", "fy", "cx", "cy", "d0", "d1", "d2", "d3", "d4"}),
                "conditional_stddev": _number(item["conditional_stddev"])} for item in parameters]
        result["conditional_uncertainty"] = projected
    if "repeatability" in raw:
        repeatability = _mapping(raw["repeatability"])
        result["repeatability"] = {"status": _enum(repeatability["status"], {"ok", "unavailable", "not_requested", "partial", "failed"}),
            "qualification": _enum(repeatability["qualification"], {"dataset_sensitivity_not_prediction_uncertainty"})}
    if "acquisition_diversity" in raw:
        diversity = _mapping(raw["acquisition_diversity"])
        spans = diversity.get("axis_spans", (0., 0.))
        if not isinstance(spans, (list, tuple)) or len(spans) != 2 or type(diversity.get("ready")) is not bool:
            raise InvalidDiagnosticContext("Invalid acquisition diversity")
        result["acquisition_diversity"] = {"quadrants": _number(diversity["quadrants"], 4, integer=True),
            "edge_views": _number(diversity["edge_views"], 300, integer=True), "scale_span": _number(diversity["scale_span"], 1),
            "axis_spans": [_number(v, 4) for v in spans], "ready": diversity["ready"]}
    return result


def observation_quality(value):
    raw = _mapping(value)
    return {key: _number(raw[key], 1e12 if key == "blur" else 1)
            for key in ("blur", "coverage", "center_x", "center_y", "tilt") if key in raw}
