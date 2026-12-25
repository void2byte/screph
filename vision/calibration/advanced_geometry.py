"""Shared rigid geometry for offline advanced calibration; no GUI or I/O."""
from dataclasses import dataclass
import re

import cv2
import numpy as np

from .contracts import CalibrationError, checked_text, finite_tuple, validate_intrinsics
from .geometry import check_undistortion_geometry, normalized_points, project_points


def matrix4(value, label="transform"):
    matrix = np.asarray(finite_tuple(value, (4, 4), label))
    rotation = matrix[:3, :3]
    if (not np.allclose(matrix[3], (0, 0, 0, 1), atol=1e-10, rtol=0)
            or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6, rtol=0)
            or not np.isclose(np.linalg.det(rotation), 1, atol=1e-6)):
        raise CalibrationError(f"{label} must be a proper rigid transform")
    if np.max(np.abs(matrix[:3, 3])) > 1e9:
        raise CalibrationError(f"Unbounded {label} translation")
    return matrix


def inverse(transform):
    result = np.eye(4)
    result[:3, :3] = transform[:3, :3].T
    result[:3, 3] = -result[:3, :3] @ transform[:3, 3]
    return result


def pose_vector(transform):
    return np.r_[cv2.Rodrigues(transform[:3, :3])[0].ravel(), transform[:3, 3]]


def pose_matrix(vector):
    result = np.eye(4)
    result[:3, :3] = cv2.Rodrigues(np.asarray(vector[:3], dtype=float))[0]
    result[:3, 3] = vector[3:6]
    return result


def points_checked(value, dimensions, label, minimum=4, maximum=4096):
    try:
        count = len(value)
    except TypeError as exc:
        raise CalibrationError(f"Invalid {label}") from exc
    if not minimum <= count <= maximum:
        raise CalibrationError(f"{label} requires {minimum} to {maximum} points")
    points = np.asarray(finite_tuple(value, (count, dimensions), label))
    if np.max(np.abs(points)) > 1e9 or len(np.unique(points, axis=0)) != count:
        raise CalibrationError(f"Duplicate or unbounded {label}")
    if np.linalg.matrix_rank(points - points.mean(axis=0)) < 2:
        raise CalibrationError(f"Degenerate {label}")
    return points


@dataclass(frozen=True)
class CameraGeometry:
    model: str
    image_size: tuple
    K: tuple
    D: tuple
    lens_ref: dict

    def __post_init__(self):
        size, camera, distortion = validate_intrinsics(self.model, self.image_size, self.K, self.D)
        check_undistortion_geometry(self.model, size, camera, distortion)
        ref = self.lens_ref
        if (not isinstance(ref, dict) or set(ref) != {"id", "revision", "digest"}
                or type(ref["revision"]) is not int or ref["revision"] < 1
                or not isinstance(ref["digest"], str) or not re.fullmatch("[0-9a-f]{64}", ref["digest"])):
            raise CalibrationError("An exact lens id/revision/digest is required")
        checked_text(ref["id"], "lens identity")
        object.__setattr__(self, "image_size", size)
        object.__setattr__(self, "K", camera)
        object.__setattr__(self, "D", distortion)
        object.__setattr__(self, "lens_ref", dict(ref))

    @classmethod
    def from_profile(cls, profile):
        return cls(profile.model, profile.image_size, profile.K, profile.D,
                   {"id": profile.id, "revision": profile.revision, "digest": profile.digest})

    def normalized(self, pixels):
        return normalized_points(pixels, self.K, self.D, self.model)

    def project(self, objects, transform):
        return project_points(objects, cv2.Rodrigues(transform[:3, :3])[0], transform[:3, 3],
                              np.asarray(self.K), np.asarray(self.D), self.model)


def estimate_pose(objects, pixels, camera):
    objects = points_checked(objects, 3, "target points", minimum=6)
    pixels = points_checked(pixels, 2, "image points", minimum=6)
    if len(objects) != len(pixels):
        raise CalibrationError("Target/image correspondences differ")
    width, height = camera.image_size
    if (pixels < 0).any() or (pixels[:, 0] >= width).any() or (pixels[:, 1] >= height).any():
        raise CalibrationError("Image correspondences lie outside the raw raster")
    success, rotation, translation = cv2.solvePnP(objects, camera.normalized(pixels), np.eye(3), None,
                                               flags=cv2.SOLVEPNP_ITERATIVE)
    if not success:
        raise CalibrationError("Target pose could not be estimated")
    transform = pose_matrix(np.r_[rotation.ravel(), translation.ravel()])
    if ((objects @ transform[:3, :3].T + transform[:3, 3])[:, 2] <= 0).any():
        raise CalibrationError("Target pose lies behind camera")
    return transform


def rms(residual):
    residual = np.asarray(residual, dtype=float)
    result = float(np.sqrt(np.mean(np.sum(residual * residual, axis=-1))))
    if not np.isfinite(result):
        raise CalibrationError("Non-finite residual")
    return result


def closure_error(reference, candidate):
    delta = inverse(reference) @ candidate
    return {"rotation_deg": float(np.linalg.norm(cv2.Rodrigues(delta[:3, :3])[0]) * 180 / np.pi),
            "translation_mm": float(np.linalg.norm(delta[:3, 3]))}


def bounded_least_squares(function, initial, *, iterations=30):
    """Damped Gauss Newton with scaled finite derivatives and bounded work.

    Uses the existing NumPy runtime. Rank/conditioning of the final Jacobian is
    returned separately from convergence, so graph connectivity cannot qualify
    a numerically unobservable rig.
    """
    vector = np.asarray(initial, dtype=float).copy()
    if not 1 <= len(vector) <= 360:
        raise CalibrationError("Optimization exceeds 360 parameters")
    residual = function(vector)
    if not np.isfinite(residual).all() or residual.size > 100_000:
        raise CalibrationError("Invalid or excessive optimization residuals")
    damping = 1e-3
    jacobian = None
    for _ in range(iterations):
        steps = 1e-6 * np.maximum(1, np.abs(vector))
        jacobian = np.column_stack([(function(vector + np.eye(1, len(vector), index).ravel() * steps[index])
                                    - residual) / steps[index] for index in range(len(vector))])
        if not np.isfinite(jacobian).all():
            raise CalibrationError("Invalid optimization derivative")
        scale = np.maximum(np.linalg.norm(jacobian, axis=0), 1e-12)
        scaled = jacobian / scale
        update = np.linalg.lstsq(np.vstack((scaled, np.sqrt(damping) * np.eye(len(vector)))),
                                 np.r_[-residual, np.zeros(len(vector))], rcond=1e-10)[0] / scale
        candidate = vector + update
        next_residual = function(candidate)
        if np.isfinite(next_residual).all() and next_residual @ next_residual < residual @ residual:
            improvement = float(residual @ residual - next_residual @ next_residual)
            vector, residual = candidate, next_residual
            damping = max(damping / 3, 1e-10)
            if np.linalg.norm(update * scale) < 1e-7 or improvement < 1e-12:
                break
        else:
            damping = min(damping * 10, 1e8)
    singular = np.linalg.svd(jacobian / np.maximum(np.linalg.norm(jacobian, axis=0), 1e-12), compute_uv=False)
    ratio = float(singular[-1] / singular[0])
    if ratio < 1e-7:
        raise CalibrationError("Calibration geometry is unobservable or degenerate")
    return vector, residual, ratio
