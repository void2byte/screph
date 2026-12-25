"""Bounded model comparison and independent fixed-profile validation."""
from dataclasses import asdict
import numpy as np

from camera_calibration.application.session import observation_from_dict
from camera_calibration.persistence import load_profile
from vision.calibration import CalibrationError, TargetSpec, solve_calibration
from vision.calibration.solver import _bounded_observations, solve_calibration_with_diagnostics
from vision.calibration.diagnostics import dataset_repeatability, fixed_profile_diagnostics, next_region


def compare_models(payload, directory):
    views = _bounded_observations(observation_from_dict(row) for row in payload["observations"])
    results = []
    for model in ("pinhole_brown5", "opencv_fisheye4"):
        try:
            result = solve_calibration(views, model, payload["validation_ids"])
            results.append({"model": model, "result": asdict(result), "status": "ok"})
        except (CalibrationError, ValueError) as exc:
            results.append({"model": model, "status": "failed", "reason": str(exc)[:2048]})
    return {"models": results, "qualification": "development_comparison",
        "warning": "Using held-out frames to select a model makes them development data; collect a new independent validation set.",
        "automatic_apply": False}


def validate_profile(payload, directory):
    profile = load_profile(payload["profile_path"])
    views = _bounded_observations(observation_from_dict(row) for row in payload["observations"])
    if len(views) < 3 or any(view.image_size != profile.image_size for view in views):
        raise CalibrationError("Validation needs at least three views at the profile resolution")
    used = set(profile.report.training_ids + profile.report.validation_ids) if profile.report else set()
    if used.intersection(view.uid for view in views):
        raise CalibrationError("New validation observations must be independent of the profile dataset")
    used_pixels = {digest for _, digest in profile.report.observation_digests} if profile.report else set()
    if used_pixels.intersection(view.image_digest for view in views):
        raise CalibrationError("Validation reuses pixels from the profile dataset")
    diagnostics = fixed_profile_diagnostics(profile, views)
    errors = [{"uid": row["uid"], "rms_px": row["rms_px"], "points": row["points"],
               "image_digest": row["image_digest"]} for row in diagnostics["views"]]
    return {"schema": "screph.optical-validation.v1", "profile_digest": profile.digest,
        "rms_px": float(np.sqrt(sum(e["rms_px"]**2*e["points"] for e in errors)/sum(e["points"] for e in errors))),
        "views": errors, "qualification": "independent_target_reprojection", "K_D_refitted": False,
        "limitations": ["operator_confirms_new_capture", "not_metric_measurement_accuracy"],
        "diagnostics": diagnostics}


def analyze_repeatability(payload, directory):
    """Explicit optional job; the normal solve never runs additional calibrations."""
    profile = load_profile(payload["profile_path"])
    if profile.report is None or payload["model"] != profile.model:
        raise CalibrationError("Repeatability requires the exact solved profile and model")
    views = _bounded_observations(observation_from_dict(row) for row in payload["observations"])
    if ({v.uid: v.image_digest for v in views} != dict(profile.report.observation_digests)
            or tuple(payload["validation_ids"]) != profile.report.validation_ids):
        raise CalibrationError("Repeatability dataset does not match the exact profile")
    result, report = solve_calibration_with_diagnostics(views, payload["model"], payload["validation_ids"])
    if result != profile.report or result.K != profile.K or result.D != profile.D:
        raise CalibrationError("Repeatability refit does not match the exact profile")
    report["profile_digest"] = profile.digest
    report["repeatability"] = dataset_repeatability(views, result)
    report["next_region"] = next_region(report)
    return {"diagnostics": report, "profile_digest": profile.digest, "qualification": "dataset_sensitivity_not_prediction_uncertainty",
            "automatic_apply": False}
