"""Explicit model dispatch and raw, same-size undistortion."""
import cv2
import numpy as np

from .contracts import CalibrationError, validate_intrinsics
from .detection import checked_image


def project_points(objects, rvec, tvec, K, D, model):
    objects = np.asarray(objects, dtype=np.float64).reshape(-1, 1, 3)
    if model == "opencv_fisheye4":
        pixels, _ = cv2.fisheye.projectPoints(objects, rvec, tvec, K, D)
    else:
        pixels, _ = cv2.projectPoints(objects, rvec, tvec, K, D)
    return pixels.reshape(-1, 2)


def normalized_points(pixels, K, D, model):
    """Invert optics with a checked pixel residual, including finite SDK failures."""
    source = np.asarray(pixels, dtype=np.float64).reshape(-1, 2)
    if not np.isfinite(source).all():
        raise CalibrationError("Non-finite optical input coordinates")
    if not len(source):
        return source.copy()
    camera, distortion = np.asarray(K, dtype=np.float64), np.asarray(D, dtype=np.float64)
    try:
        if model == "opencv_fisheye4":
            normalized = cv2.fisheye.undistortPoints(source.reshape(-1, 1, 2), camera, distortion,
                criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 40, 1e-11))
        else:
            normalized = cv2.undistortPointsIter(source.reshape(-1, 1, 2), camera, distortion, None, None,
                (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 40, 1e-11))
        normalized = normalized.reshape(-1, 2)
        rays = np.column_stack((normalized, np.ones(len(normalized))))
        projected = project_points(rays, np.zeros(3), np.zeros(3), camera, distortion, model)
    except cv2.error as exc:
        raise CalibrationError("Optical coordinate inversion failed") from exc
    # fisheye can return a finite -1e6 sentinel, or rays past the forward
    # hemisphere. Brown iteration can also stop with an inaccurate finite value.
    if (not np.isfinite(normalized).all() or not np.isfinite(projected).all()
            or np.any(np.linalg.norm(projected - source, axis=1) > 1e-6)):
        raise CalibrationError("Optical coordinate inversion is outside its converged domain")
    return normalized


def check_undistortion_geometry(model, image_size, K, D):
    """Reject finite yet folding distortion maps over the destination raster.

    Checks a 33x25 geometric grid. This is an admission safety check, not a
    measured accuracy/FOV claim for the real lens or unsampled sub-pixel cells.
    """
    size, matrix, distortion = validate_intrinsics(model, image_size, K, D)
    camera, coefficients = np.asarray(matrix), np.asarray(distortion)
    width, height = size
    x, y = np.meshgrid(np.linspace(0, width - 1, 33), np.linspace(0, height - 1, 25))
    objects = np.column_stack(((x.ravel() - camera[0, 2]) / camera[0, 0], (y.ravel() - camera[1, 2]) / camera[1, 1], np.ones(x.size)))
    try:
        mapped = project_points(objects, np.zeros(3), np.zeros(3), camera, coefficients, model).reshape(25, 33, 2)
    except cv2.error as exc:
        raise CalibrationError("Unable to construct undistortion geometry") from exc
    if not np.isfinite(mapped).all() or np.max(np.abs(mapped)) > max(size) * 1000:
        raise CalibrationError("Unbounded undistortion geometry")
    horizontal, vertical = mapped[:-1, 1:] - mapped[:-1, :-1], mapped[1:, :-1] - mapped[:-1, :-1]
    determinants = horizontal[..., 0] * vertical[..., 1] - horizontal[..., 1] * vertical[..., 0]
    # Both axes require more than one raw pixel to admit a meaningful raster.
    if min(size) < 2 or (determinants <= 1e-10).any():
        raise CalibrationError("Distortion folds or collapses the raw-image geometry")


def undistort_image(image, calibration):
    """Return same-size pixels with K unchanged; input must be raw/untransformed.

    No resize/crop, Canvas mapping, source binding, or automatic application is
    implied. Consumers must bind this geometry to their exact raw source.
    """
    source = checked_image(image)
    if (source.shape[1], source.shape[0]) != tuple(calibration.image_size):
        raise CalibrationError("Raw image size does not match calibration geometry")
    check_undistortion_geometry(calibration.model, calibration.image_size, calibration.K, calibration.D)
    camera, distortion = np.asarray(calibration.K, dtype=np.float64), np.asarray(calibration.D, dtype=np.float64)
    try:
        if calibration.model == "opencv_fisheye4":
            # Avoid two full float maps for a bounded but large raster.
            return cv2.fisheye.undistortImage(source, camera, distortion, Knew=camera, new_size=tuple(calibration.image_size))
        return cv2.undistort(source, camera, distortion, None, camera)
    except cv2.error as exc:
        raise CalibrationError("OpenCV undistortion failed") from exc
