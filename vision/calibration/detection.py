"""Bounded board detection with correspondences in raw source pixels."""
import hashlib

import cv2
import numpy as np

from .contracts import CalibrationError, DetectionResult, Observation, ObservationQuality, TargetSpec, image_size_checked


def checked_image(image):
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3):
        raise CalibrationError("Expected uint8 grayscale, BGR or BGRA raw image")
    if image.ndim == 3 and image.shape[2] not in (3, 4):
        raise CalibrationError("Expected BGR or BGRA raw image")
    image_size_checked((image.shape[1], image.shape[0]))
    return np.ascontiguousarray(image)


def target_board(target: TargetSpec):
    """Build the exact ChArUco target, without executing external code."""
    if not isinstance(target, TargetSpec) or target.kind != "charuco":
        raise CalibrationError("Expected a ChArUco target")
    if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
        raise CalibrationError("Installed OpenCV lacks ChArUco detection")
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, target.dictionary))
    return cv2.aruco.CharucoBoard((target.columns, target.rows), target.square_size, target.square_size * target.marker_ratio, dictionary)


def _quality(gray, corners=None):
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if corners is None:
        return ObservationQuality(blur=blur)
    xy = np.asarray(corners).reshape(-1, 2)
    height, width = gray.shape
    area = float(cv2.contourArea(cv2.convexHull(xy.astype(np.float32)))) / (width * height)
    center = xy.mean(axis=0) / (width, height)
    # This is a projective slant heuristic, not a recovered physical angle.
    covariance = np.linalg.eigvalsh(np.cov((xy / (width, height)).T))
    tilt = 1.0 - float(np.sqrt(max(covariance[0], 0) / max(covariance[1], 1e-12)))
    return ObservationQuality(blur, min(1.0, area), float(center[0]), float(center[1]), tilt)


def detect_target(image_bgr, target: TargetSpec, observation_id: str) -> DetectionResult:
    image = checked_image(image_bgr)
    if not isinstance(target, TargetSpec):
        raise CalibrationError("Expected TargetSpec")
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY if image.shape[2] == 3 else cv2.COLOR_BGRA2GRAY)
    try:
        if target.kind == "checkerboard":
            found, corners = cv2.findChessboardCornersSB(gray, (target.columns, target.rows), cv2.CALIB_CB_NORMALIZE_IMAGE)
            if not found:
                return DetectionResult(None, "target_not_found", _quality(gray))
            objects = np.zeros((target.columns * target.rows, 3), dtype=np.float64)
            objects[:, :2] = np.mgrid[0:target.columns, 0:target.rows].T.reshape(-1, 2) * target.square_size
        elif target.kind.startswith("circles_"):
            flags = cv2.CALIB_CB_ASYMMETRIC_GRID if target.kind == "circles_asymmetric" else cv2.CALIB_CB_SYMMETRIC_GRID
            found, corners = cv2.findCirclesGrid(gray, (target.columns, target.rows), flags=flags)
            if not found:
                return DetectionResult(None, "target_not_found", _quality(gray))
            objects = np.zeros((target.columns * target.rows, 3), dtype=np.float64)
            objects[:, :2] = [(2 * x + y % 2, y) if target.kind == "circles_asymmetric" else (x, y)
                             for y in range(target.rows) for x in range(target.columns)]
            objects *= target.square_size
        else:
            board = target_board(target)
            corners, ids, _, _ = cv2.aruco.CharucoDetector(board).detectBoard(gray)
            if corners is None or ids is None or len(ids) < 6:
                return DetectionResult(None, "insufficient_target_corners", _quality(gray))
            objects = np.asarray(board.getChessboardCorners(), dtype=np.float64)[ids.ravel()]
        pixels = corners.reshape(-1, 2)
        quality = _quality(gray, pixels)
        # Digest decoded input pixels and shape, independent of PNG encoding.
        digest = hashlib.sha256(str(image.shape).encode("ascii") + image.tobytes()).hexdigest()
        observation = Observation(observation_id, (image.shape[1], image.shape[0]), objects, pixels, digest, quality)
        return DetectionResult(observation, "detected", quality)
    except cv2.error as exc:
        raise CalibrationError(f"OpenCV target detection failed: {exc}") from exc
