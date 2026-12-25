"""Conditional local intrinsic covariance with each training pose marginalized.

This estimates random corner-noise propagation under the fitted optical model.
It does not account for board manufacturing, detection bias, optical model bias,
correlated corners, source changes or extrapolation beyond observed geometry.
"""
from __future__ import annotations

import numpy as np

from .contracts import CalibrationError
from .geometry import normalized_points, project_points


def _optics(calibration, parameters):
    camera = np.asarray(calibration.K).copy()
    camera[0, 0], camera[1, 1], camera[0, 2], camera[1, 2] = parameters[:4]
    return camera, parameters[4:]


def conditional_intrinsic_uncertainty(calibration, training_poses, *, columns=8, rows=6):
    """Central finite differences, scaled Schur information, local delta method.

    No new optimizer runs or held-out pixels are used. The residual variance is
    estimated using all training correspondences and fitted degrees of freedom.
    Rank/condition rejection exposes weak geometry instead of zero uncertainty.
    """
    report = {"status": "unavailable", "qualification": "conditional_local_linear_model",
        "protocol": "scaled_projection_jacobian_pose_marginalization",
        "held_out_used_for_estimation": False, "grid": [],
        "assumptions": ["independent_isotropic_corner_noise", "exact_target_geometry", "correct_optical_model",
                        "local_linearization", "training_poses_are_fitted_nuisance_parameters"],
        "limitations": ["not_qualified_prediction_accuracy", "no_systematic_error_estimate",
                        "no_independent_session_validation", "no_coverage_guarantee"]}
    if not training_poses:
        return {**report, "reason": "no_training_observations"}
    camera, distortion = np.asarray(calibration.K), np.asarray(calibration.D)
    parameters = np.array([camera[0, 0], camera[1, 1], camera[0, 2], camera[1, 2], *distortion])
    width, height = calibration.image_size
    scales = np.array([width, height, width, height, *np.ones(len(distortion))])
    names = ["fx", "fy", "cx", "cy", *[f"d{i}" for i in range(len(distortion))]]
    count = len(parameters)
    information = np.zeros((count, count))
    squared_error = 0.0
    correspondence_count = 0
    step = 1e-5
    for observation, rvec, tvec in training_poses:
        rotation, translation = np.asarray(rvec).reshape(3), np.asarray(tvec).reshape(3)
        def projected(p=parameters, rv=rotation, tv=translation):
            K, D = _optics(calibration, p)
            return project_points(observation.object_points, rv, tv, K, D, calibration.model).reshape(-1)
        predicted = projected()
        residual = predicted - np.asarray(observation.image_points).reshape(-1)
        squared_error += float(residual @ residual)
        correspondence_count += len(observation.image_points)
        global_jacobian = np.empty((len(predicted), count))
        for index in range(count):
            delta = np.zeros(count)
            delta[index] = step * scales[index]
            global_jacobian[:, index] = (projected(parameters + delta) - projected(parameters - delta)) / (2 * step)
        pose_jacobian = np.empty((len(predicted), 6))
        translation_scale = max(1e-12, float(np.linalg.norm(translation)))
        for index in range(6):
            dr, dt = np.zeros(3), np.zeros(3)
            if index < 3:
                dr[index] = step
            else:
                dt[index - 3] = step * translation_scale
            pose_jacobian[:, index] = (projected(rv=rotation + dr, tv=translation + dt)
                                      - projected(rv=rotation - dr, tv=translation - dt)) / (2 * step)
        if not np.isfinite(global_jacobian).all() or not np.isfinite(pose_jacobian).all():
            return {**report, "reason": "non_finite_projection_derivative", "view_id": observation.uid}
        left, singular, _ = np.linalg.svd(pose_jacobian, full_matrices=False)
        if len(singular) < 6 or singular[-1] <= singular[0] * 1e-10:
            return {**report, "reason": "rank_deficient_training_pose", "view_id": observation.uid}
        nuisance = left[:, :6]
        reduced = global_jacobian - nuisance @ (nuisance.T @ global_jacobian)
        information += reduced.T @ reduced
    dof = correspondence_count * 2 - 6 * len(training_poses) - count
    report.update(training_points=correspondence_count, degrees_of_freedom=dof, parameter_count=count)
    if dof <= 0 or not np.isfinite(information).all():
        return {**report, "reason": "insufficient_residual_degrees_of_freedom"}
    eigenvalues, eigenvectors = np.linalg.eigh(information)
    if eigenvalues[-1] <= 0 or eigenvalues[0] <= eigenvalues[-1] * 1e-12:
        return {**report, "reason": "rank_deficient_or_ill_conditioned_intrinsics"}
    variance = squared_error / dof
    dimensionless_covariance = (eigenvectors * (variance / eigenvalues)) @ eigenvectors.T
    covariance = dimensionless_covariance * scales[:, None] * scales[None, :]
    report.update(status="ok", estimated_corner_variance_px2=variance,
        scaled_information_condition=float(eigenvalues[-1] / eigenvalues[0]),
        parameters=[{"name": name, "conditional_stddev": float(np.sqrt(max(0, covariance[index, index])))}
                    for index, name in enumerate(names)], parameter_covariance=covariance.tolist(),
        grid_quantity="conditional_normalized_ray_standard_error_scaled_by_baseline_focal_length")
    focal_scale = np.array([camera[0, 0], camera[1, 1]])
    for row in range(rows):
        for column in range(columns):
            pixel = [[(column + .5) * width / columns, (row + .5) * height / rows]]
            cell = {"column": column, "row": row, "rms_px_equivalent": None}
            jacobian = np.empty((2, count))
            try:
                for index in range(count):
                    delta = np.zeros(count)
                    delta[index] = step * scales[index]
                    plus_K, plus_D = _optics(calibration, parameters + delta)
                    minus_K, minus_D = _optics(calibration, parameters - delta)
                    plus = normalized_points(pixel, plus_K, plus_D, calibration.model)[0]
                    minus = normalized_points(pixel, minus_K, minus_D, calibration.model)[0]
                    jacobian[:, index] = (plus - minus) * focal_scale / (2 * delta[index])
                propagated = jacobian @ covariance @ jacobian.T
                cell["rms_px_equivalent"] = float(np.sqrt(max(0, np.trace(propagated))))
            except CalibrationError:
                cell["reason"] = "outside_converged_inverse_domain"
            report["grid"].append(cell)
    return report
