"""Metric plane calibration, bounded applicability and independent controls."""
import math

import cv2
import numpy as np

from .advanced_geometry import CameraGeometry, inverse, points_checked, rms, pose_matrix
from .contracts import CalibrationError, checked_text, finite_tuple, image_size_checked


def _pixels(points, camera):
    if camera is None:
        return np.asarray(points, float)
    normalized = camera.normalized(points)
    matrix = np.asarray(camera.K)
    return normalized * (matrix[0, 0], matrix[1, 1]) + (matrix[0, 2], matrix[1, 2])


def _homography(points, matrix):
    homogeneous = np.column_stack((np.asarray(points), np.ones(len(points)))) @ np.asarray(matrix).T
    if (np.abs(homogeneous[:, 2]) < 1e-10).any():
        raise CalibrationError("Plane transform crosses the projective horizon")
    return homogeneous[:, :2] / homogeneous[:, 2, None]


def solve_plane(image_points, plane_points_mm, validation_image_points, validation_plane_points_mm,
                *, image_size, frame="measurement_plane", camera=None, height_range_mm=(0.0, 0.0),
                validation_tolerance_mm=1.0):
    """Homography uses training controls only; validation never changes it.

    Height bounds describe an operator-confirmed physical operating envelope;
    fitting a plane does not establish out-of-plane accuracy.
    """
    size = image_size_checked(image_size)
    checked_text(frame, "plane frame")
    training = points_checked(image_points, 2, "training image points")
    objects = points_checked(plane_points_mm, 2, "training plane points")
    held = points_checked(validation_image_points, 2, "independent image points", minimum=3)
    held_objects = points_checked(validation_plane_points_mm, 2, "independent plane points", minimum=3)
    if len(training) != len(objects) or len(held) != len(held_objects):
        raise CalibrationError("Plane correspondence counts differ")
    if any(np.array_equal(a, b) for a in training for b in held):
        raise CalibrationError("Independent plane controls duplicate training points")
    for values in (training, held):
        if (values < 0).any() or (values[:, 0] >= size[0]).any() or (values[:, 1] >= size[1]).any():
            raise CalibrationError("Plane controls lie outside the declared raw raster")
    heights = finite_tuple(height_range_mm, (2,), "height range")
    if heights[0] > heights[1] or not heights[0] <= 0 <= heights[1]:
        raise CalibrationError("Height envelope must include the reference plane z=0")
    if type(validation_tolerance_mm) not in (float, int) or not math.isfinite(validation_tolerance_mm) or validation_tolerance_mm <= 0:
        raise CalibrationError("Plane validation tolerance must be positive millimetres")
    if camera is not None and (not isinstance(camera, CameraGeometry) or camera.image_size != size):
        raise CalibrationError("Plane lens geometry differs from the declared raw raster")
    if camera is None and heights != (0, 0):
        raise CalibrationError("Known-height plane measurements require lens geometry and a metric plane pose")
    pixels, held_pixels = _pixels(training, camera), _pixels(held, camera)
    matrix, _ = cv2.findHomography(pixels, objects, method=0)
    if matrix is None or not np.isfinite(matrix).all() or np.linalg.cond(matrix) > 1e12:
        raise CalibrationError("Degenerate plane homography")
    hull = cv2.convexHull(pixels.astype(np.float32)).reshape(-1, 2)
    if any(cv2.pointPolygonTest(hull, tuple(point), False) < 0 for point in held_pixels):
        raise CalibrationError("Independent controls must lie inside the calibrated working region")
    train_residual = _homography(pixels, matrix) - objects
    residual = _homography(held_pixels, matrix) - held_objects
    errors = np.linalg.norm(residual, axis=1)
    pose = None
    if camera is not None:
        # Decompose the metric plane-to-pixel homography. Point coordinates fix
        # origin/XY and their cross product fixes the right-handed +Z normal.
        basis = np.linalg.inv(np.asarray(camera.K)) @ np.linalg.inv(matrix)
        norms = (np.linalg.norm(basis[:, 0]), np.linalg.norm(basis[:, 1]))
        consistency_error = max(abs(norms[0] - norms[1]) / max(norms),
                                abs(np.dot(basis[:, 0], basis[:, 1])) / (norms[0] * norms[1]))
        if heights != (0, 0) and consistency_error > .02:
            raise CalibrationError("Plane homography is inconsistent with metric lens pose; known-height measurement is blocked")
        scale = 2 / (np.linalg.norm(basis[:, 0]) + np.linalg.norm(basis[:, 1]))
        if basis[2, 2] * scale < 0:
            scale = -scale
        first, second, translation = basis[:, 0] * scale, basis[:, 1] * scale, basis[:, 2] * scale
        rotation = np.column_stack((first, second, np.cross(first, second)))
        u, _, vt = np.linalg.svd(rotation)
        rotation = u @ np.diag((1, 1, np.linalg.det(u @ vt))) @ vt
        pose = np.eye(4)
        pose[:3, :3], pose[:3, 3] = rotation, translation
        if ((np.column_stack((objects, np.zeros(len(objects)))) @ rotation.T + translation)[:, 2] <= 0).any():
            raise CalibrationError("Metric plane pose lies behind camera")
    return {"task": "plane", "units": "mm", "frame": frame,
            "axis_convention": "right-handed plane XY; Z normal; origin from control coordinates",
            "input_space": "raw_image_px", "image_size": list(size),
            "H_plane_from_corrected_px": matrix.tolist(), "working_polygon_corrected_px": hull.tolist(),
            "working_polygon_plane_mm": cv2.convexHull(objects.astype(np.float32)).reshape(-1, 2).tolist(),
            "height_range_mm": list(heights), "lens": None if camera is None else {
                "model": camera.model, "image_size": list(camera.image_size), "K": camera.K,
                "D": camera.D, "lens_ref": camera.lens_ref},
            "T_camera_from_plane": None if pose is None else pose.tolist(),
            "training_rms_mm": rms(train_residual), "validation_rms_mm": rms(residual),
            "validation_max_mm": float(errors.max()), "validation_tolerance_mm": float(validation_tolerance_mm),
            "qualified": bool(errors.max() <= validation_tolerance_mm),
            "warnings": ["Height envelope is an operator constraint; off-plane accuracy is not measured"] if heights != (0, 0) else [],
            "solver_provenance": "OpenCV " + cv2.__version__ + " findHomography direct; independent point controls"}


def map_plane_points(result, points, *, height_mm=0.0, input_to_calibrated=None, require_qualified=True):
    if result.get("task") != "plane" or result.get("units") != "mm":
        raise CalibrationError("Expected millimetre plane calibration")
    if require_qualified and result.get("qualified") is not True:
        raise CalibrationError("Plane independent validation did not pass")
    if type(height_mm) not in (int, float) or not math.isfinite(height_mm) or not result["height_range_mm"][0] <= height_mm <= result["height_range_mm"][1]:
        raise CalibrationError("Object height is outside the calibrated plane envelope")
    count = len(points)
    if not 1 <= count <= 4096:
        raise CalibrationError("Measurement requires 1 to 4096 points")
    pixels = np.asarray(finite_tuple(points, (count, 2), "measurement points"))
    if input_to_calibrated is not None:
        transform = np.asarray(finite_tuple(input_to_calibrated, (3, 3), "crop/resize mapping"))
        # Restrict the consumer adaptation to known axis-aligned crop/resize.
        if (not np.allclose(transform[2], (0, 0, 1)) or transform[0, 1] != 0
                or transform[1, 0] != 0 or transform[0, 0] <= 0 or transform[1, 1] <= 0):
            raise CalibrationError("Plane adaptation requires an explicit positive crop/resize mapping")
        pixels = _homography(pixels, transform)
    camera = CameraGeometry(**result["lens"]) if result.get("lens") else None
    pixels = _pixels(pixels, camera)
    hull = np.asarray(result["working_polygon_corrected_px"], np.float32)
    if any(cv2.pointPolygonTest(hull, tuple(point), False) < -1e-5 for point in pixels):
        raise CalibrationError("Measurement is outside the calibrated working plane region")
    if height_mm == 0:
        return _homography(pixels, result["H_plane_from_corrected_px"])
    if camera is None or result.get("T_camera_from_plane") is None:
        raise CalibrationError("Known-height measurement requires a calibrated metric plane pose")
    pose = np.asarray(result["T_camera_from_plane"])
    plane_from_camera = inverse(pose)
    normalized = (pixels - [camera.K[0][2], camera.K[1][2]]) / [camera.K[0][0], camera.K[1][1]]
    rays = np.column_stack((normalized, np.ones(len(pixels)))) @ plane_from_camera[:3, :3].T
    origin = plane_from_camera[:3, 3]
    if (np.abs(rays[:, 2]) < 1e-10).any():
        raise CalibrationError("Known-height measurement rays are parallel to plane")
    distance = (height_mm - origin[2]) / rays[:, 2]
    if (distance <= 0).any():
        raise CalibrationError("Known-height measurement plane lies behind camera")
    mapped = (origin + rays * distance[:, None])[:, :2]
    physical_hull = np.asarray(result["working_polygon_plane_mm"], np.float32)
    if any(cv2.pointPolygonTest(physical_hull, tuple(point), False) < -1e-5 for point in mapped):
        raise CalibrationError("Known-height measurement is outside the calibrated metric plane region")
    return mapped


def measure_plane_distance(result, first, second, **kwargs):
    values = map_plane_points(result, [first, second], **kwargs)
    return float(np.linalg.norm(values[1] - values[0]))


def estimate_camera_pose(image_points, object_points_mm, camera, *, ambiguity_ratio=1.2):
    """Expose both IPPE planar poses; a comparable alternate is a blocker."""
    objects = points_checked(object_points_mm, 3, "pose reference", minimum=6)
    pixels = points_checked(image_points, 2, "pose pixels", minimum=6)
    if type(ambiguity_ratio) not in (int, float) or not math.isfinite(ambiguity_ratio) or ambiguity_ratio < 1:
        raise CalibrationError("Pose ambiguity ratio must be finite and at least one")
    if len(objects) != len(pixels) or not np.allclose(objects[:, 2], 0, atol=1e-9):
        raise CalibrationError("IPPE reference must be an XY plane with matching points")
    if not isinstance(camera, CameraGeometry):
        raise CalibrationError("Pose requires an exact camera geometry")
    if (pixels < 0).any() or (pixels[:, 0] >= camera.image_size[0]).any() or (pixels[:, 1] >= camera.image_size[1]).any():
        raise CalibrationError("Pose reference pixels lie outside the raw raster")
    count, rotations, translations, _ = cv2.solvePnPGeneric(objects, camera.normalized(pixels), np.eye(3), None,
                                                          flags=cv2.SOLVEPNP_IPPE)
    candidates = []
    for rotation, translation in zip(rotations, translations):
        transform = pose_matrix(np.r_[rotation.ravel(), translation.ravel()])
        if ((objects @ transform[:3, :3].T + transform[:3, 3])[:, 2] > 0).all():
            candidates.append({"T_camera_from_reference": transform.tolist(),
                               "rms_px": rms(camera.project(objects, transform) - pixels)})
    candidates.sort(key=lambda row: row["rms_px"])
    if count == 0 or not candidates:
        raise CalibrationError("No positive-depth pose candidate")
    ambiguous = len(candidates) > 1 and candidates[1]["rms_px"] <= max(1e-6, candidates[0]["rms_px"] * ambiguity_ratio)
    return {"task": "camera_pose", "units": "mm", "lens_ref": camera.lens_ref,
            "candidates": candidates, "ambiguous": ambiguous, "qualified": not ambiguous,
            "solver_provenance": "OpenCV " + cv2.__version__ + " solvePnPGeneric IPPE"}
