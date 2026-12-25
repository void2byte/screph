"""Mono solvers with independent views and explicit admission limits."""
from collections.abc import Iterable

import cv2
import numpy as np

from .contracts import CalibrationError, CalibrationResult, MAX_VIEWS, MODELS, Observation, ViewError
from .geometry import check_undistortion_geometry, normalized_points, project_points


def _residuals(objects, pixels, rvec, tvec, camera, distortion, model):
    predicted = project_points(objects, rvec, tvec, camera, distortion, model)
    residual = predicted - np.asarray(pixels).reshape(-1, 2)
    error = float(np.sqrt(np.mean(np.sum(residual * residual, axis=1))))
    if not np.isfinite(error):
        raise CalibrationError("Non-finite reprojection error")
    # A negative-depth planar pose is not an admissible validation result.
    rotation, _ = cv2.Rodrigues(rvec)
    transformed = np.asarray(objects).reshape(-1, 3) @ rotation.T + np.asarray(tvec).reshape(1, 3)
    if (transformed[:, 2] <= 0).any():
        raise CalibrationError("Target pose lies behind the camera")
    return residual


def _rms(objects, pixels, rvec, tvec, camera, distortion, model):
    residual = _residuals(objects, pixels, rvec, tvec, camera, distortion, model)
    return float(np.sqrt(np.mean(np.sum(residual * residual, axis=1))))


def _heldout_pose(observation, camera, distortion, model):
    objects = np.asarray(observation.object_points, dtype=np.float64)
    pixels = np.asarray(observation.image_points, dtype=np.float64).reshape(-1, 1, 2)
    # Fit only the held-out pose in converged normalized rays; K/D stay frozen.
    normalized = normalized_points(pixels, camera, distortion, model)
    success, rvec, tvec = cv2.solvePnP(objects, normalized, np.eye(3), None, flags=cv2.SOLVEPNP_ITERATIVE)
    if not success:
        raise CalibrationError("Unable to estimate held-out target pose")
    _residuals(objects, pixels, rvec, tvec, camera, distortion, model)
    return rvec, tvec


def _heldout_error(observation, camera, distortion, model):
    rvec, tvec = _heldout_pose(observation, camera, distortion, model)
    return _rms(observation.object_points, observation.image_points, rvec, tvec, camera, distortion, model)


def _bounded_observations(values: Iterable[Observation]):
    result = []
    for item in values:
        if len(result) == MAX_VIEWS:
            raise CalibrationError("Dataset exceeds 300 observations")
        if not isinstance(item, Observation):
            raise CalibrationError("Dataset contains an invalid observation")
        result.append(item)
    if not result:
        raise CalibrationError("No observations supplied")
    if len({v.uid for v in result}) != len(result):
        raise CalibrationError("Duplicate observation identities")
    if len({v.image_digest for v in result}) != len(result):
        raise CalibrationError("Duplicate raw-image digest")
    # Different encodings or externally supplied digests cannot manufacture a
    # second view from the very same detected geometry.
    signatures = {(v.object_points, v.image_points) for v in result}
    if len(signatures) != len(result):
        raise CalibrationError("Duplicate target correspondences")
    if len({v.image_size for v in result}) != 1:
        raise CalibrationError("Mixed raw-image dimensions")
    return result


def _solve_calibration(observations, model="pinhole_brown5", validation_ids=(), *, min_training_views=8, min_validation_views=3, diagnostics=False):
    """Train intrinsics on admitted views; held-out views fit pose only.

    Reduced minimums are explicit exploratory admission, recorded as warnings.
    Such results are not qualified profiles even if training residual is low.
    """
    if model not in MODELS:
        raise CalibrationError("Unsupported lens model")
    if type(min_training_views) is not int or not 3 <= min_training_views <= MAX_VIEWS:
        raise CalibrationError("Training admission minimum must be at least three")
    if type(min_validation_views) is not int or not 0 <= min_validation_views <= MAX_VIEWS:
        raise CalibrationError("Invalid held-out admission minimum")
    views = _bounded_observations(observations)
    held_ids = []
    for uid in validation_ids:
        if len(held_ids) == MAX_VIEWS or not isinstance(uid, str):
            raise CalibrationError("Invalid or excessive held-out identities")
        held_ids.append(uid)
    held_ids = tuple(held_ids)
    if len(set(held_ids)) != len(held_ids) or not set(held_ids) <= {v.uid for v in views}:
        raise CalibrationError("Unknown or duplicate held-out identities")
    train = [v for v in views if v.uid not in held_ids]
    held = [v for v in views if v.uid in held_ids]
    if len(train) < min_training_views or len(held) < min_validation_views:
        raise CalibrationError(f"Need at least {min_training_views} training and {min_validation_views} held-out observations")
    size = views[0].image_size
    objects = [np.asarray(v.object_points, dtype=np.float64).reshape(-1, 1, 3) for v in train]
    pixels = [np.asarray(v.image_points, dtype=np.float64).reshape(-1, 1, 2) for v in train]
    try:
        if model == "opencv_fisheye4":
            camera = np.array(((size[0], 0, size[0] / 2), (0, size[0], size[1] / 2), (0, 0, 1)), dtype=np.float64)
            distortion = np.zeros((4, 1), dtype=np.float64)
            flags = cv2.fisheye.CALIB_RECOMPUTE_EXTRINSIC | cv2.fisheye.CALIB_CHECK_COND | cv2.fisheye.CALIB_FIX_SKEW
            _, camera, distortion, rvecs, tvecs = cv2.fisheye.calibrate(objects, pixels, size, camera, distortion, flags=flags, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-9))
        else:
            _, camera, distortion, rvecs, tvecs = cv2.calibrateCamera([o.astype(np.float32) for o in objects], [p.astype(np.float32) for p in pixels], size, None, None, flags=0, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-9))
        distortion = distortion.ravel()
        check_undistortion_geometry(model, size, camera, distortion)
        poses = list(zip(train, rvecs, tvecs))
        poses.extend((v, *_heldout_pose(v, camera, distortion, model)) for v in held)
        errors = [ViewError(v.uid, _rms(v.object_points, v.image_points, rv, tv, camera, distortion, model), v.uid in held_ids)
                  for v, rv, tv in poses]
    except cv2.error as exc:
        raise CalibrationError(f"OpenCV calibration failed: {exc}") from exc
    # Aggregate actual squared pixel residuals, weighting different ChArUco counts.
    counts = {v.uid: len(v.image_points) for v in views}
    def aggregate(selected):
        selected_errors = [v for v in errors if v.held_out == selected]
        return float(np.sqrt(sum(v.rms ** 2 * counts[v.uid] for v in selected_errors) / sum(counts[v.uid] for v in selected_errors)))
    warnings = []
    if len(train) < 8 or len(held) < 3:
        warnings.append("exploratory_admission_below_8_training_3_heldout")
    if not held:
        warnings.append("no_independent_validation")
    qualities = [v.quality for v in train]
    if max(q.center_x for q in qualities) - min(q.center_x for q in qualities) < .15 or max(q.center_y for q in qualities) - min(q.center_y for q in qualities) < .15:
        warnings.append("limited_image_coverage_diversity")
    if max(q.coverage for q in qualities) - min(q.coverage for q in qualities) < .05:
        warnings.append("limited_target_size_diversity")
    if max(q.tilt for q in qualities) - min(q.tilt for q in qualities) < .1:
        warnings.append("limited_projective_slant_diversity")
    training_rms = aggregate(False)
    heldout_rms = aggregate(True) if held else None
    if heldout_rms is not None and heldout_rms > max(1.0, training_rms * 3):
        warnings.append("heldout_error_exceeds_training_error")
    result = CalibrationResult(model, size, camera, distortion, training_rms, heldout_rms, tuple(errors), tuple(warnings), f"OpenCV {cv2.__version__}; {model}; raw_image_px; pose_only_heldout", tuple(v.uid for v in train), tuple(v.uid for v in held), tuple((v.uid, v.image_digest) for v in views))
    if diagnostics:
        from .diagnostics import calibration_diagnostics
        return result, calibration_diagnostics(result, poses)
    return result


def solve_calibration(observations, model="pinhole_brown5", validation_ids=(), *, min_training_views=8, min_validation_views=3) -> CalibrationResult:
    """Fit intrinsics on training views and evaluate frozen optics on held-out poses."""
    return _solve_calibration(observations, model, validation_ids, min_training_views=min_training_views,
                             min_validation_views=min_validation_views)


def solve_calibration_with_diagnostics(observations, model="pinhole_brown5", validation_ids=(), *, min_training_views=8, min_validation_views=3):
    """Return a compact profile result and a separate bounded residual artifact.

    Training vectors use the actual optimizer poses, rather than a second pose
    fit that would change the error being explained. Hold-out K/D stay frozen.
    """
    return _solve_calibration(observations, model, validation_ids, min_training_views=min_training_views,
                             min_validation_views=min_validation_views, diagnostics=True)
