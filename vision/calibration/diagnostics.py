"""Observed reprojection errors and bounded dataset sensitivity, never uncertainty.

All residuals are projected minus detected raw-image pixels. Statistics and
spatial cells use every admitted correspondence; only the visual vector list
is thinned to keep the worker artifact below its JSON transport limit.
"""
from __future__ import annotations

import cv2
import numpy as np

from .contracts import CalibrationError
from .geometry import normalized_points, project_points

GRID_COLUMNS, GRID_ROWS = 8, 6
MAX_VECTOR_POINTS = 128
MAX_REPEATABILITY_REFITS = 6


def error_statistics(residuals):
    values = np.asarray(residuals, dtype=float).reshape(-1, 2)
    if not len(values):
        return {"points": 0, "rms_px": None, "median_px": None, "p95_px": None, "max_px": None}
    if not np.isfinite(values).all():
        raise CalibrationError("Non-finite diagnostic residuals")
    lengths = np.linalg.norm(values, axis=1)
    return {"points": len(values), "rms_px": float(np.sqrt(np.mean(lengths**2))),
            "median_px": float(np.median(lengths)), "p95_px": float(np.percentile(lengths, 95)),
            "max_px": float(lengths.max())}


def _spatial_grid(rows, image_size):
    cells = [[] for _ in range(GRID_COLUMNS * GRID_ROWS)]
    view_ids = [set() for _ in cells]
    width, height = image_size
    for uid, pixels, residuals in rows:
        xs = np.minimum((pixels[:, 0] * GRID_COLUMNS / width).astype(int), GRID_COLUMNS - 1)
        ys = np.minimum((pixels[:, 1] * GRID_ROWS / height).astype(int), GRID_ROWS - 1)
        for cell in np.unique(ys * GRID_COLUMNS + xs):
            cells[cell].append(residuals[(ys * GRID_COLUMNS + xs) == cell])
            view_ids[cell].add(uid)
    result = []
    for index, parts in enumerate(cells):
        residuals = np.concatenate(parts) if parts else np.empty((0, 2))
        stats = error_statistics(residuals)
        result.append({"column": index % GRID_COLUMNS, "row": index // GRID_COLUMNS,
                       "view_count": len(view_ids[index]), **stats,
                       "mean_dx_px": float(residuals[:, 0].mean()) if len(residuals) else None,
                       "mean_dy_px": float(residuals[:, 1].mean()) if len(residuals) else None})
    return {"columns": GRID_COLUMNS, "rows": GRID_ROWS, "coordinate_space": "raw_image_px", "cells": result}


def _report(calibration, poses, validation_ids):
    from .solver import _residuals
    camera, distortion = np.asarray(calibration.K), np.asarray(calibration.D)
    report_rows, all_rows = [], {False: [], True: []}
    for observation, rvec, tvec in poses:
        pixels = np.asarray(observation.image_points)
        residuals = _residuals(observation.object_points, pixels, rvec, tvec, camera, distortion, calibration.model)
        held = observation.uid in validation_ids
        indices = np.linspace(0, len(pixels) - 1, min(MAX_VECTOR_POINTS, len(pixels)), dtype=int)
        # Keep the worst observed residual visible even when dense targets need
        # thinning. Statistics still use all correspondences, not this sample.
        worst = int(np.argmax(np.linalg.norm(residuals, axis=1)))
        if worst not in indices:
            indices[-1] = worst
            indices.sort()
        report_rows.append({"uid": observation.uid, "image_digest": observation.image_digest,
            "held_out": held, **error_statistics(residuals),
            "point_indices": indices.tolist(), "image_points": pixels[indices].tolist(),
            "residual_vectors": residuals[indices].tolist(), "vectors_sampled": len(indices) != len(pixels),
            "rvec": np.asarray(rvec).reshape(3).tolist(), "tvec": np.asarray(tvec).reshape(3).tolist()})
        all_rows[held].append((observation.uid, pixels, residuals))
    partitions = {}
    for held, label in ((False, "training"), (True, "held_out")):
        rows = all_rows[held]
        residuals = np.concatenate([r[2] for r in rows]) if rows else np.empty((0, 2))
        partitions[label] = {"view_count": len(rows), **error_statistics(residuals),
                             "grid": _spatial_grid(rows, calibration.image_size)}
    report = {"schema": "screph.calibration-diagnostics.v1", "model": calibration.model,
        "image_size": list(calibration.image_size), "coordinate_space": "raw_image_px",
        "residual_direction": "projected_minus_observed", "views": report_rows, **partitions,
        "limits": {"visual_vectors_per_view": MAX_VECTOR_POINTS, "statistics_use_all_points": True},
        "repeatability": {"status": "not_requested", "qualification": "dataset_sensitivity_not_prediction_uncertainty"},
        "limitations": ["target_reprojection_only", "not_metric_measurement_accuracy",
                        "coverage_is_not_error_or_uncertainty", "vector_sampling_does_not_change_statistics"]}
    from .uncertainty import conditional_intrinsic_uncertainty
    training_poses = [pose for pose in poses if pose[0].uid not in validation_ids]
    try:
        report["conditional_uncertainty"] = conditional_intrinsic_uncertainty(calibration, training_poses)
    except (CalibrationError, cv2.error, np.linalg.LinAlgError, FloatingPointError) as exc:
        report["conditional_uncertainty"] = {"status": "unavailable", "reason": "numerical_estimation_failed",
            "detail": str(exc)[:1024], "qualification": "conditional_local_linear_model", "grid": []}
    report["next_region"] = next_region(report)
    return report


def calibration_diagnostics(calibration, poses):
    return _report(calibration, poses, set(calibration.validation_ids))


def fixed_profile_diagnostics(profile, observations):
    """Independent observations fit poses only. Admission is the caller's job."""
    from .solver import _heldout_pose
    camera, distortion = np.asarray(profile.K), np.asarray(profile.D)
    poses = [(view, *_heldout_pose(view, camera, distortion, profile.model)) for view in observations]
    return _report(profile, poses, {view.uid for view in observations})


def next_region(report):
    """An explainable coverage/error heuristic; no reachable pose optimization."""
    grid = report["training"]["grid"]
    cells = grid["cells"]
    if not report["training"]["view_count"]:
        return {"status": "unavailable", "reason": "no_training_observations"}
    max_views = max(1, max(cell["view_count"] for cell in cells))
    max_error = max((cell["p95_px"] or 0 for cell in cells), default=0)
    sensitivity = report.get("repeatability", {}).get("grid", [])
    maximum = max((cell.get("rms_px_equivalent") or 0 for cell in sensitivity), default=0)
    uncertainty = report.get("conditional_uncertainty", {}).get("grid", [])
    max_uncertainty = max((cell.get("rms_px_equivalent") or 0 for cell in uncertainty), default=0)
    ranked = []
    for index, cell in enumerate(cells):
        scarcity = 1 - cell["view_count"] / max_views
        error = (cell["p95_px"] or 0) / max_error if max_error else 0
        variation = (sensitivity[index].get("rms_px_equivalent") or 0) / maximum if maximum and sensitivity else 0
        conditional_error = (uncertainty[index].get("rms_px_equivalent") or 0) / max_uncertainty if max_uncertainty else 0
        ranked.append((scarcity + .25 * error + .25 * variation + conditional_error, index))
    _, index = max(ranked, key=lambda pair: (pair[0], -pair[1]))
    cell = cells[index]
    return {"status": "heuristic", "column": cell["column"], "row": cell["row"],
        "center_normalized": [(cell["column"] + .5) / grid["columns"], (cell["row"] + .5) / grid["rows"]],
        "view_count": cell["view_count"], "observed_p95_px": cell["p95_px"],
        "conditional_standard_error_px_equivalent": uncertainty[index].get("rms_px_equivalent") if uncertainty else None,
        "reason": "conditional_ray_error_with_training_coverage" if max_uncertainty else "low_training_coverage_with_observed_error_and_optional_refit_sensitivity",
        "action": "collect_target_in_region_with_varied_tilt_and_distance",
        "qualification": "next_region_proxy_not_physical_pose_optimization" if max_uncertainty else "heuristic_not_uncertainty_optimization", "automatic_motion": False}


def dataset_repeatability(observations, baseline, *, max_refits=MAX_REPEATABILITY_REFITS):
    """At most six delete-group refits; held-out pixels never enter fitting.

    Spread measures sensitivity of THIS dataset to omitted training groups.
    It is neither independent-session repeatability nor a calibrated confidence
    interval. Failure of a replicate stays visible instead of disappearing.
    """
    from .solver import solve_calibration
    if type(max_refits) is not int or not 2 <= max_refits <= MAX_REPEATABILITY_REFITS:
        raise CalibrationError("Repeatability requires two to six bounded refits")
    training = [view for view in observations if view.uid in baseline.training_ids]
    if len(training) < 8:
        return {"status": "unavailable", "reason": "need_eight_training_views",
                "qualification": "dataset_sensitivity_not_prediction_uncertainty"}
    groups = np.array_split(np.arange(len(training)), min(max_refits, len(training)))
    width, height = baseline.image_size
    x, y = np.meshgrid((np.arange(GRID_COLUMNS) + .5) * width / GRID_COLUMNS,
                       (np.arange(GRID_ROWS) + .5) * height / GRID_ROWS)
    grid_pixels = np.column_stack((x.ravel(), y.ravel()))
    # Invalid inverse rays remain explicitly absent in the sensitivity grid.
    rays, parameters, records = [], [], []
    for group in groups:
        omitted = {training[int(index)].uid for index in group}
        record = {"omitted_ids": sorted(omitted)}
        try:
            fit = solve_calibration([v for v in training if v.uid not in omitted], baseline.model,
                                    min_training_views=3, min_validation_views=0)
            camera, distortion = np.asarray(fit.K), np.asarray(fit.D)
            values = np.full((len(grid_pixels), 2), np.nan)
            for index, pixel in enumerate(grid_pixels):
                try:
                    values[index] = normalized_points([pixel], camera, distortion, fit.model)[0]
                except CalibrationError:
                    pass
            rays.append(values)
            parameters.append([camera[0, 0], camera[1, 1], camera[0, 2], camera[1, 2], *fit.D])
            record.update(status="ok", training_rms_px=fit.training_rms)
        except (CalibrationError, cv2.error) as exc:
            record.update(status="failed", reason=str(exc)[:1024])
        records.append(record)
    report = {"status": "ok" if len(rays) == len(groups) else "partial" if len(rays) >= 2 else "failed",
        "protocol": "deterministic_balanced_delete_group_refits", "attempted_refits": len(groups),
        "successful_refits": len(rays), "replicates": records, "held_out_used_for_fitting": False,
        "qualification": "dataset_sensitivity_not_prediction_uncertainty",
        "limitations": ["same_acquisition_dataset", "no_confidence_interval", "no_systematic_error_estimate",
                        "not_independent_session_repeatability"], "grid": []}
    if len(rays) < 2:
        return report
    values = np.asarray(parameters)
    report["parameters"] = [{"name": name, "mean": float(values[:, index].mean()),
                             "sample_stddev": float(values[:, index].std(ddof=1))}
                            for index, name in enumerate(["fx", "fy", "cx", "cy", *[f"d{i}" for i in range(len(baseline.D))]])]
    samples = np.asarray(rays)
    scale = np.asarray((baseline.K[0][0], baseline.K[1][1]))
    for index in range(len(grid_pixels)):
        vectors = samples[:, index]
        valid = np.isfinite(vectors).all(axis=1)
        rms = None
        if valid.all():
            centered = (vectors - vectors.mean(axis=0)) * scale
            rms = float(np.sqrt(np.mean(np.sum(centered**2, axis=1))))
        report["grid"].append({"column": index % GRID_COLUMNS, "row": index // GRID_COLUMNS,
            "valid_refits": int(valid.sum()), "rms_px_equivalent": rms})
    report["grid_quantity"] = "normalized_ray_spread_scaled_by_baseline_focal_length"
    return report
