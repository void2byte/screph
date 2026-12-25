"""Qt-free, immutable contracts for raw-image mono camera calibration."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Sequence

import numpy as np

MAX_PIXELS = 40_000_000
MAX_VIEWS = 300
MAX_POINTS = 4096
MODELS = {"pinhole_brown5": 5, "opencv_fisheye4": 4}


class CalibrationError(ValueError):
    """Input or computed calibration cannot safely satisfy the contract."""


def image_size_checked(value: Sequence[int]) -> tuple[int, int]:
    if not isinstance(value, (tuple, list)) or len(value) != 2 or any(type(v) is not int or not 1 <= v <= 16384 for v in value):
        raise CalibrationError("Image size must contain two bounded positive integers")
    if value[0] * value[1] > MAX_PIXELS:
        raise CalibrationError("Image exceeds calibration pixel limit")
    return tuple(value)


def finite_tuple(value, shape: tuple[int, ...], label: str):
    try:
        # Booleans and numeric strings are not JSON numeric contract values.
        raw = np.asarray(value, dtype=object)
        if raw.shape != shape or any(type(v) not in (int, float, np.float32, np.float64, np.int32, np.int64) for v in raw.flat):
            raise CalibrationError(f"Invalid {label} shape or numeric values")
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CalibrationError(f"Invalid {label}") from exc
    if not np.isfinite(array).all():
        raise CalibrationError(f"Non-finite {label}")
    if len(shape) == 1:
        return tuple(float(v) for v in array)
    return tuple(tuple(float(v) for v in row) for row in array)


def checked_text(value: str, label: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not value and not empty) or len(value.encode("utf-8")) > 512 or "\x00" in value:
        raise CalibrationError(f"Invalid {label}")
    return value


@dataclass(frozen=True)
class TargetSpec:
    """Checkerboard inner-corner counts; ChArUco square counts. Units explicit."""
    kind: str = "checkerboard"
    columns: int = 9
    rows: int = 6
    square_size: float = 1.0
    metric: bool = False
    marker_ratio: float = 0.7
    dictionary: str = "DICT_4X4_50"

    def __post_init__(self):
        if self.kind not in ("checkerboard", "charuco", "circles_symmetric", "circles_asymmetric"):
            raise CalibrationError("Unsupported calibration target")
        if any(type(v) is not int or not 3 <= v <= 64 for v in (self.columns, self.rows)):
            raise CalibrationError("Target dimensions must be integers between 3 and 64")
        for label, value in (("square size", self.square_size), ("marker ratio", self.marker_ratio)):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise CalibrationError(f"Invalid {label}")
        if not 0 < self.square_size <= 1e6 or not 0.1 <= self.marker_ratio <= 0.9:
            raise CalibrationError("Invalid target size or marker ratio")
        if type(self.metric) is not bool:
            raise CalibrationError("Target metric flag must be boolean")
        if self.dictionary not in ("DICT_4X4_50", "DICT_4X4_100", "DICT_5X5_100", "DICT_6X6_250"):
            raise CalibrationError("Unsupported ChArUco dictionary")


@dataclass(frozen=True)
class ObservationQuality:
    blur: float = 0.0
    coverage: float = 0.0
    center_x: float = 0.5
    center_y: float = 0.5
    tilt: float = 0.0

    def __post_init__(self):
        values = finite_tuple((self.blur, self.coverage, self.center_x, self.center_y, self.tilt), (5,), "quality")
        if values[0] < 0 or any(not 0 <= v <= 1 for v in values[1:]):
            raise CalibrationError("Invalid quality range")


@dataclass(frozen=True)
class Observation:
    uid: str
    image_size: tuple[int, int]
    object_points: tuple[tuple[float, float, float], ...]
    image_points: tuple[tuple[float, float], ...]
    image_digest: str
    quality: ObservationQuality = ObservationQuality()

    def __post_init__(self):
        checked_text(self.uid, "observation id")
        object.__setattr__(self, "image_size", image_size_checked(self.image_size))
        try:
            count = len(self.object_points)
        except TypeError as exc:
            raise CalibrationError("Invalid object points") from exc
        if not 6 <= count <= MAX_POINTS:
            raise CalibrationError("Observation requires 6 to 4096 correspondences")
        objects = finite_tuple(self.object_points, (count, 3), "object points")
        pixels = finite_tuple(self.image_points, (count, 2), "image points")
        if not isinstance(self.image_digest, str) or not re.fullmatch("[0-9a-f]{64}", self.image_digest):
            raise CalibrationError("Observation requires a SHA-256 image digest")
        points = np.asarray(objects)
        if np.max(np.abs(points)) > 1e9 or np.linalg.matrix_rank(points - points.mean(axis=0)) < 2:
            raise CalibrationError("Degenerate object points")
        image = np.asarray(pixels)
        if (image < 0).any() or (image[:, 0] >= self.image_size[0]).any() or (image[:, 1] >= self.image_size[1]).any():
            raise CalibrationError("Points lie outside the raw image")
        if len(np.unique(image, axis=0)) != count or len(np.unique(points, axis=0)) != count:
            raise CalibrationError("Duplicate correspondences")
        if np.linalg.matrix_rank(image - image.mean(axis=0)) < 2:
            raise CalibrationError("Degenerate image points")
        if not isinstance(self.quality, ObservationQuality):
            raise CalibrationError("Invalid observation quality")
        object.__setattr__(self, "object_points", objects)
        object.__setattr__(self, "image_points", pixels)


@dataclass(frozen=True)
class DetectionResult:
    observation: Observation | None
    reason: str
    quality: ObservationQuality


@dataclass(frozen=True)
class ViewError:
    uid: str
    rms: float
    held_out: bool

    def __post_init__(self):
        checked_text(self.uid, "view id")
        if type(self.rms) not in (int, float) or not math.isfinite(self.rms) or self.rms < 0 or type(self.held_out) is not bool:
            raise CalibrationError("Invalid view error")


def validate_intrinsics(model, image_size, K, D):
    size = image_size_checked(image_size)
    if model not in MODELS:
        raise CalibrationError("Unsupported lens model")
    matrix = finite_tuple(K, (3, 3), "camera matrix")
    distortion = finite_tuple(D, (MODELS[model],), "distortion coefficients")
    camera = np.asarray(matrix)
    if not np.allclose(camera[2], (0, 0, 1), atol=1e-12, rtol=0) or abs(camera[0, 1]) > 1e-12 or abs(camera[1, 0]) > 1e-12:
        raise CalibrationError("Camera matrix must have canonical zero-skew form")
    if not 0 < camera[0, 0] <= 100 * size[0] or not 0 < camera[1, 1] <= 100 * size[1]:
        raise CalibrationError("Camera focal lengths must be finite, positive and bounded")
    if not 0 <= camera[0, 2] < size[0] or not 0 <= camera[1, 2] < size[1] or abs(np.linalg.det(camera)) < 1e-12:
        raise CalibrationError("Invalid principal point or singular camera matrix")
    return size, matrix, distortion


@dataclass(frozen=True)
class CalibrationResult:
    model: str
    image_size: tuple[int, int]
    K: tuple[tuple[float, float, float], ...]
    D: tuple[float, ...]
    training_rms: float
    heldout_rms: float | None
    view_errors: tuple[ViewError, ...]
    warnings: tuple[str, ...]
    solver_provenance: str
    training_ids: tuple[str, ...]
    validation_ids: tuple[str, ...]
    observation_digests: tuple[tuple[str, str], ...]

    def __post_init__(self):
        size, matrix, distortion = validate_intrinsics(self.model, self.image_size, self.K, self.D)
        object.__setattr__(self, "image_size", size)
        object.__setattr__(self, "K", matrix)
        object.__setattr__(self, "D", distortion)
        if type(self.training_rms) not in (int, float) or not math.isfinite(self.training_rms) or self.training_rms < 0:
            raise CalibrationError("Invalid training error")
        if self.heldout_rms is not None and (type(self.heldout_rms) not in (int, float) or not math.isfinite(self.heldout_rms) or self.heldout_rms < 0):
            raise CalibrationError("Invalid held-out error")
        train, held = tuple(self.training_ids), tuple(self.validation_ids)
        if not train or len(train) + len(held) > MAX_VIEWS or len(set(train + held)) != len(train + held):
            raise CalibrationError("Invalid training/validation identities")
        for uid in train + held:
            checked_text(uid, "view id")
        if bool(held) != (self.heldout_rms is not None):
            raise CalibrationError("Held-out report does not match its observations")
        views = tuple(self.view_errors)
        if any(not isinstance(v, ViewError) for v in views) or len(views) != len(train + held) or {v.uid for v in views} != set(train + held):
            raise CalibrationError("View report does not match its observations")
        if any(v.held_out != (v.uid in held) for v in views):
            raise CalibrationError("Incorrect training/held-out report role")
        warnings = tuple(self.warnings)
        if len(warnings) > 30:
            raise CalibrationError("Too many report warnings")
        for warning in warnings:
            checked_text(warning, "warning")
        checked_text(self.solver_provenance, "solver provenance")
        object.__setattr__(self, "view_errors", views)
        object.__setattr__(self, "warnings", warnings)
        object.__setattr__(self, "training_ids", train)
        object.__setattr__(self, "validation_ids", held)
        pairs = tuple(tuple(pair) for pair in self.observation_digests)
        if any(len(pair) != 2 for pair in pairs) or {pair[0] for pair in pairs} != set(train + held) or len(pairs) != len(train + held):
            raise CalibrationError("Observation digests do not match the report")
        if any(not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) for _, digest in pairs):
            raise CalibrationError("Invalid report observation digest")
        if len({pair[1] for pair in pairs}) != len(pairs):
            raise CalibrationError("Repeated report observation pixels")
        object.__setattr__(self, "observation_digests", pairs)
