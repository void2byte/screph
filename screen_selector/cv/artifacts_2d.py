"""Qt-free immutable contracts for 2D transforms and feature tracks.

Schema v1 uses row-major matrix storage and homogeneous column-vector math::

    p_target = matrix @ [x_source, y_source, 1].T

Coordinates are continuous pixel-center coordinates.  The contracts describe geometry and
diagnostics only; OpenCV inverse sampling flags remain an implementation detail of warp kernels.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from numbers import Integral, Real
from typing import Any, Mapping, Sequence

import numpy as np

from project_core.serialization import (
    freeze_json_mapping as _freeze_mapping,
    freeze_json_value as _freeze_json,
    thaw_json_value as _thaw_json,
)


FRAME_TRANSFORM_2D_SCHEMA = "screph.frame_transform_2d.v1"
FEATURE_TRACK_SET_2D_SCHEMA = "screph.feature_track_set_2d.v1"

_AFFINE_LAST_ROW = np.asarray((0.0, 0.0, 1.0), dtype=np.float64)
_AFFINE_TOLERANCE = 1e-9
_SINGULAR_TOLERANCE = 1e-12
_MODELS = {"translation", "euclidean", "similarity", "affine", "optical"}
_DIRECTIONS = {"source_to_target", "target_to_source"}
_MODEL_RANK = {
    "translation": 0,
    "euclidean": 1,
    "similarity": 2,
    "affine": 3,
}

Matrix3x3 = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]
Point2D = tuple[float, float]
Size2D = tuple[int, int]


def _normalize_frame_ref(value: Any, *, label: str) -> str | Mapping[str, Any]:
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            raise ValueError(f"{label} must not be empty.")
        return normalized
    if isinstance(value, Mapping):
        if not value:
            raise ValueError(f"{label} identity payload must not be empty.")
        frozen = _freeze_json(value, label=label)
        assert isinstance(frozen, Mapping)
        return frozen
    raise ValueError(f"{label} must be a stable string or JSON object identity.")


def _normalize_space(value: Any, *, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} must not be empty.")
    return normalized


def _normalize_size(value: Sequence[Any], *, label: str) -> Size2D:
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a (width, height) pair.") from exc
    if len(items) != 2:
        raise ValueError(f"{label} must contain exactly width and height.")
    normalized: list[int] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, Integral):
            raise ValueError(f"{label} values must be integers.")
        number = int(item)
        if number <= 0:
            raise ValueError(f"{label} values must be positive.")
        normalized.append(number)
    return normalized[0], normalized[1]


def _normalize_nonnegative_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{label} must be an integer.")
    normalized = int(value)
    if normalized < 0:
        raise ValueError(f"{label} must be non-negative.")
    return normalized


def _normalize_optional_float(
    value: Any,
    *,
    label: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{label} must be a finite number or null.")
    normalized = float(value)
    if not math.isfinite(normalized):
        raise ValueError(f"{label} must be finite.")
    if minimum is not None and normalized < minimum:
        raise ValueError(f"{label} must be at least {minimum}.")
    if maximum is not None and normalized > maximum:
        raise ValueError(f"{label} must be at most {maximum}.")
    return normalized


def _normalize_matrix(value: Any) -> Matrix3x3:
    try:
        matrix = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("matrix must be convertible to a finite 3x3 array.") from exc
    if matrix.shape != (3, 3):
        raise ValueError(f"matrix must have shape (3, 3), got {matrix.shape!r}.")
    if not np.all(np.isfinite(matrix)):
        raise ValueError("matrix must contain only finite values.")
    return tuple(
        tuple(float(matrix[row, column]) for column in range(3))
        for row in range(3)
    )  # type: ignore[return-value]


def _normalize_points(value: Sequence[Any], *, label: str) -> tuple[Point2D, ...]:
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a sequence of (x, y) points.") from exc
    if not items:
        return ()
    try:
        points = np.asarray(items, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain numeric (x, y) points.") from exc
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError(f"{label} must have shape (N, 2), got {points.shape!r}.")
    if not np.all(np.isfinite(points)):
        raise ValueError(f"{label} must contain only finite coordinates.")
    return tuple((float(point[0]), float(point[1])) for point in points)


def _normalize_issues(value: Sequence[Mapping[str, Any]] | None) -> tuple[Mapping[str, Any], ...]:
    issues: list[Mapping[str, Any]] = []
    for index, item in enumerate(tuple(value or ())):
        if not isinstance(item, Mapping):
            raise ValueError(f"issues[{index}] must be a JSON object.")
        code = str(item.get("code") or "").strip()
        if not code:
            raise ValueError(f"issues[{index}].code must not be empty.")
        issues.append(_freeze_mapping(item, label=f"issues[{index}]"))
    return tuple(issues)


def _opposite_direction(direction: str) -> str:
    return "target_to_source" if direction == "source_to_target" else "source_to_target"


@dataclass(frozen=True, slots=True, kw_only=True)
class FrameTransform2D:
    matrix: Matrix3x3
    model: str
    direction: str
    source_space: str
    target_space: str
    source_frame_ref: str | Mapping[str, Any]
    target_frame_ref: str | Mapping[str, Any]
    source_size: Size2D
    target_size: Size2D
    valid: bool
    overlap_ratio: float | None = None
    inlier_count: int = 0
    sample_count: int = 0
    residual: float | None = None
    quality: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    issues: tuple[Mapping[str, Any], ...] = ()
    schema_version: str = FRAME_TRANSFORM_2D_SCHEMA
    pixel_mapping: Any = None

    def __post_init__(self) -> None:
        if str(self.schema_version or "") != FRAME_TRANSFORM_2D_SCHEMA:
            raise ValueError(
                f"Unsupported FrameTransform2D schema version: {self.schema_version!r}."
            )
        model = str(self.model or "").strip().lower()
        if model not in _MODELS:
            raise ValueError(f"Unsupported 2D transform model: {self.model!r}.")
        from vision.calibration.mapping import PixelMapping
        mapping = self.pixel_mapping
        if isinstance(mapping, dict):
            mapping = PixelMapping.from_data(mapping)
        if (model == "optical") != isinstance(mapping, PixelMapping):
            raise ValueError("Optical transforms require an exact pixel mapping")
        object.__setattr__(self, "pixel_mapping", mapping)
        direction = str(self.direction or "").strip().lower()
        if direction not in _DIRECTIONS:
            raise ValueError(f"Unsupported 2D transform direction: {self.direction!r}.")
        matrix = _normalize_matrix(self.matrix)
        matrix_array = np.asarray(matrix, dtype=np.float64)
        if not np.allclose(
            matrix_array[2],
            _AFFINE_LAST_ROW,
            rtol=0.0,
            atol=_AFFINE_TOLERANCE,
        ):
            raise ValueError(
                "Affine-family FrameTransform2D matrix must end with [0, 0, 1]."
            )

        inlier_count = _normalize_nonnegative_int(
            self.inlier_count,
            label="inlier_count",
        )
        sample_count = _normalize_nonnegative_int(
            self.sample_count,
            label="sample_count",
        )
        if inlier_count > sample_count:
            raise ValueError("inlier_count must not exceed sample_count.")
        if not isinstance(self.valid, bool):
            raise ValueError("valid must be a boolean.")

        object.__setattr__(self, "schema_version", FRAME_TRANSFORM_2D_SCHEMA)
        object.__setattr__(self, "matrix", matrix)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "direction", direction)
        object.__setattr__(
            self,
            "source_space",
            _normalize_space(self.source_space, label="source_space"),
        )
        object.__setattr__(
            self,
            "target_space",
            _normalize_space(self.target_space, label="target_space"),
        )
        object.__setattr__(
            self,
            "source_frame_ref",
            _normalize_frame_ref(self.source_frame_ref, label="source_frame_ref"),
        )
        object.__setattr__(
            self,
            "target_frame_ref",
            _normalize_frame_ref(self.target_frame_ref, label="target_frame_ref"),
        )
        object.__setattr__(
            self,
            "source_size",
            _normalize_size(self.source_size, label="source_size"),
        )
        object.__setattr__(
            self,
            "target_size",
            _normalize_size(self.target_size, label="target_size"),
        )
        object.__setattr__(self, "valid", bool(self.valid))
        object.__setattr__(
            self,
            "overlap_ratio",
            _normalize_optional_float(
                self.overlap_ratio,
                label="overlap_ratio",
                minimum=0.0,
                maximum=1.0,
            ),
        )
        object.__setattr__(self, "inlier_count", inlier_count)
        object.__setattr__(self, "sample_count", sample_count)
        object.__setattr__(
            self,
            "residual",
            _normalize_optional_float(self.residual, label="residual", minimum=0.0),
        )
        object.__setattr__(
            self,
            "quality",
            _freeze_mapping(self.quality, label="quality"),
        )
        object.__setattr__(
            self,
            "provenance",
            _freeze_mapping(self.provenance, label="provenance"),
        )
        object.__setattr__(self, "issues", _normalize_issues(self.issues))

    def normalized_matrix(self) -> np.ndarray:
        """Return a read-only float64 matrix using the schema-v1 convention."""

        if self.pixel_mapping is not None:
            raise ValueError("Optical transform is nonlinear; use map_points or pixel_transform")
        matrix = np.asarray(self.matrix, dtype=np.float64).copy()
        matrix.setflags(write=False)
        return matrix

    def pixel_transform(self):
        if not self.valid:
            raise ValueError("Cannot consume an invalid FrameTransform2D.")
        return self.pixel_mapping if self.pixel_mapping is not None else self.normalized_matrix()

    def map_points(self, points: Sequence[Any]) -> tuple[Point2D, ...]:
        if not self.valid:
            raise ValueError("Cannot map points with an invalid FrameTransform2D.")
        normalized = _normalize_points(points, label="points")
        if not normalized:
            return ()
        array = np.asarray(normalized, dtype=np.float64)
        if self.pixel_mapping is not None:
            return tuple(tuple(float(v) for v in point) for point in self.pixel_mapping.map_points(array))
        homogeneous = np.concatenate(
            (array, np.ones((array.shape[0], 1), dtype=np.float64)),
            axis=1,
        )
        mapped = (self.normalized_matrix() @ homogeneous.T).T
        denominator = mapped[:, 2]
        if np.any(np.abs(denominator) <= _SINGULAR_TOLERANCE):
            raise ValueError("Transform maps at least one point to an invalid homogeneous value.")
        coordinates = mapped[:, :2] / denominator[:, None]
        if not np.all(np.isfinite(coordinates)):
            raise ValueError("Transform produced non-finite point coordinates.")
        return tuple((float(point[0]), float(point[1])) for point in coordinates)

    def inverse(self) -> "FrameTransform2D":
        if not self.valid:
            raise ValueError("Cannot invert an invalid FrameTransform2D.")
        matrix = np.eye(3) if self.pixel_mapping is not None else self.normalized_matrix()
        determinant = float(np.linalg.det(matrix))
        if not math.isfinite(determinant) or abs(determinant) <= _SINGULAR_TOLERANCE:
            raise ValueError("Cannot invert a singular FrameTransform2D.")
        inverse_matrix = np.linalg.inv(matrix)
        return FrameTransform2D(
            matrix=inverse_matrix,
            pixel_mapping=self.pixel_mapping.inverted() if self.pixel_mapping is not None else None,
            model=self.model,
            direction=_opposite_direction(self.direction),
            source_space=self.target_space,
            target_space=self.source_space,
            source_frame_ref=_thaw_json(self.target_frame_ref),
            target_frame_ref=_thaw_json(self.source_frame_ref),
            source_size=self.target_size,
            target_size=self.source_size,
            valid=True,
            overlap_ratio=self.overlap_ratio,
            inlier_count=self.inlier_count,
            sample_count=self.sample_count,
            residual=None,
            quality={
                "operation": "inverse",
                "source_quality": _thaw_json(self.quality),
            },
            provenance={
                "operation": "inverse",
                "source_provenance": _thaw_json(self.provenance),
            },
            issues=tuple(_thaw_json(issue) for issue in self.issues),
        )

    def then(self, next_transform: "FrameTransform2D") -> "FrameTransform2D":
        if not isinstance(next_transform, FrameTransform2D):
            raise ValueError("next_transform must be a FrameTransform2D.")
        if not self.valid or not next_transform.valid:
            raise ValueError("Cannot compose invalid FrameTransform2D values.")
        if self.direction != next_transform.direction:
            raise ValueError("Transform directions must match for composition.")
        compatibility = (
            ("space", self.target_space, next_transform.source_space),
            ("frame_ref", self.target_frame_ref, next_transform.source_frame_ref),
            ("size", self.target_size, next_transform.source_size),
        )
        for label, actual, expected in compatibility:
            if actual != expected:
                raise ValueError(
                    f"Transform composition {label} mismatch: {actual!r} != {expected!r}."
                )
        mapping = None
        if self.pixel_mapping is not None or next_transform.pixel_mapping is not None:
            from vision.calibration.mapping import PixelMapping
            left = self.pixel_mapping or PixelMapping.from_matrix(self.normalized_matrix())
            mapping = left.then(next_transform.pixel_transform())
            matrix, model = np.eye(3), "optical"
        else:
            matrix = next_transform.normalized_matrix() @ self.normalized_matrix()
            model = max((self.model, next_transform.model), key=_MODEL_RANK.__getitem__)
        overlap_ratio = (
            min(self.overlap_ratio, next_transform.overlap_ratio)
            if self.overlap_ratio is not None and next_transform.overlap_ratio is not None
            else None
        )
        return FrameTransform2D(
            matrix=matrix,
            pixel_mapping=mapping,
            model=model,
            direction=self.direction,
            source_space=self.source_space,
            target_space=next_transform.target_space,
            source_frame_ref=_thaw_json(self.source_frame_ref),
            target_frame_ref=_thaw_json(next_transform.target_frame_ref),
            source_size=self.source_size,
            target_size=next_transform.target_size,
            valid=True,
            overlap_ratio=overlap_ratio,
            inlier_count=0,
            sample_count=0,
            residual=None,
            quality={
                "operation": "compose",
                "left": _thaw_json(self.quality),
                "right": _thaw_json(next_transform.quality),
            },
            provenance={
                "operation": "compose",
                "left": _thaw_json(self.provenance),
                "right": _thaw_json(next_transform.provenance),
            },
            issues=tuple(
                _thaw_json(issue) for issue in (*self.issues, *next_transform.issues)
            ),
        )

    def to_data(self) -> dict[str, Any]:
        return {
            "schema_version": FRAME_TRANSFORM_2D_SCHEMA,
            "matrix": [list(row) for row in self.matrix],
            "model": self.model,
            "direction": self.direction,
            "source_space": self.source_space,
            "target_space": self.target_space,
            "source_frame_ref": _thaw_json(self.source_frame_ref),
            "target_frame_ref": _thaw_json(self.target_frame_ref),
            "source_size": list(self.source_size),
            "target_size": list(self.target_size),
            "valid": self.valid,
            "overlap_ratio": self.overlap_ratio,
            "inlier_count": self.inlier_count,
            "sample_count": self.sample_count,
            "residual": self.residual,
            "quality": _thaw_json(self.quality),
            "provenance": _thaw_json(self.provenance),
            "issues": [_thaw_json(issue) for issue in self.issues],
            **({"pixel_mapping": self.pixel_mapping.to_data()} if self.pixel_mapping is not None else {}),
        }

    @classmethod
    def from_data(cls, value: Any) -> "FrameTransform2D":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("FrameTransform2D data must be a JSON object.")
        schema_version = str(value.get("schema_version") or "")
        if schema_version != FRAME_TRANSFORM_2D_SCHEMA:
            raise ValueError(
                f"Unsupported FrameTransform2D schema version: {schema_version!r}."
            )
        return cls(
            schema_version=schema_version,
            matrix=value.get("matrix"),
            pixel_mapping=value.get("pixel_mapping"),
            model=value.get("model"),
            direction=value.get("direction"),
            source_space=value.get("source_space"),
            target_space=value.get("target_space"),
            source_frame_ref=value.get("source_frame_ref"),
            target_frame_ref=value.get("target_frame_ref"),
            source_size=value.get("source_size"),
            target_size=value.get("target_size"),
            valid=value.get("valid"),
            overlap_ratio=value.get("overlap_ratio"),
            inlier_count=value.get("inlier_count", 0),
            sample_count=value.get("sample_count", 0),
            residual=value.get("residual"),
            quality=value.get("quality") or {},
            provenance=value.get("provenance") or {},
            issues=tuple(value.get("issues") or ()),
        )


def _normalize_track_ids(value: Sequence[Any]) -> tuple[str | int, ...]:
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError("track_ids must be a sequence.") from exc
    normalized: list[str | int] = []
    identities: set[tuple[type[Any], str | int]] = set()
    for index, item in enumerate(items):
        if isinstance(item, bool) or not isinstance(item, (str, Integral)):
            raise ValueError(f"track_ids[{index}] must be a non-empty string or integer.")
        track_id: str | int
        if isinstance(item, str):
            track_id = item.strip()
            if not track_id:
                raise ValueError(f"track_ids[{index}] must not be empty.")
        else:
            track_id = int(item)
        identity = (type(track_id), track_id)
        if identity in identities:
            raise ValueError(f"track_ids must be unique; duplicate {track_id!r}.")
        identities.add(identity)
        normalized.append(track_id)
    return tuple(normalized)


def _normalize_status(value: Sequence[Any]) -> tuple[str, ...]:
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError("status must be a per-track sequence.") from exc
    normalized: list[str] = []
    for index, item in enumerate(items):
        marker = (
            "valid"
            if item is True
            else "rejected"
            if item is False
            else str(item or "").strip().lower()
        )
        if marker not in {"valid", "rejected"}:
            raise ValueError(
                f"status[{index}] must be 'valid', 'rejected', true or false."
            )
        normalized.append(marker)
    return tuple(normalized)


def _normalize_track_errors(
    value: Sequence[Any] | None,
    *,
    label: str,
    track_count: int,
) -> tuple[float | None, ...] | None:
    if value is None:
        return None
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a per-track sequence or null.") from exc
    if len(items) != track_count:
        raise ValueError(f"{label} length must match track_ids length.")
    return tuple(
        _normalize_optional_float(item, label=f"{label}[{index}]", minimum=0.0)
        for index, item in enumerate(items)
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureTrackSet2D:
    source_frame_ref: str | Mapping[str, Any]
    target_frame_ref: str | Mapping[str, Any]
    source_space: str
    target_space: str
    source_size: Size2D
    target_size: Size2D
    track_ids: tuple[str | int, ...]
    source_points: tuple[Point2D, ...]
    target_points: tuple[Point2D, ...]
    status: tuple[str, ...]
    lk_error: tuple[float | None, ...] | None = None
    fb_error: tuple[float | None, ...] | None = None
    coverage: float | None = None
    provenance: Mapping[str, Any] = field(default_factory=dict)
    issues: tuple[Mapping[str, Any], ...] = ()
    schema_version: str = FEATURE_TRACK_SET_2D_SCHEMA

    def __post_init__(self) -> None:
        if str(self.schema_version or "") != FEATURE_TRACK_SET_2D_SCHEMA:
            raise ValueError(
                f"Unsupported FeatureTrackSet2D schema version: {self.schema_version!r}."
            )
        track_ids = _normalize_track_ids(self.track_ids)
        source_points = _normalize_points(self.source_points, label="source_points")
        target_points = _normalize_points(self.target_points, label="target_points")
        status = _normalize_status(self.status)
        track_count = len(track_ids)
        lengths = {
            "source_points": len(source_points),
            "target_points": len(target_points),
            "status": len(status),
        }
        for label, length in lengths.items():
            if length != track_count:
                raise ValueError(f"{label} length must match track_ids length.")

        object.__setattr__(self, "schema_version", FEATURE_TRACK_SET_2D_SCHEMA)
        object.__setattr__(
            self,
            "source_frame_ref",
            _normalize_frame_ref(self.source_frame_ref, label="source_frame_ref"),
        )
        object.__setattr__(
            self,
            "target_frame_ref",
            _normalize_frame_ref(self.target_frame_ref, label="target_frame_ref"),
        )
        object.__setattr__(
            self,
            "source_space",
            _normalize_space(self.source_space, label="source_space"),
        )
        object.__setattr__(
            self,
            "target_space",
            _normalize_space(self.target_space, label="target_space"),
        )
        object.__setattr__(
            self,
            "source_size",
            _normalize_size(self.source_size, label="source_size"),
        )
        object.__setattr__(
            self,
            "target_size",
            _normalize_size(self.target_size, label="target_size"),
        )
        object.__setattr__(self, "track_ids", track_ids)
        object.__setattr__(self, "source_points", source_points)
        object.__setattr__(self, "target_points", target_points)
        object.__setattr__(self, "status", status)
        object.__setattr__(
            self,
            "lk_error",
            _normalize_track_errors(
                self.lk_error,
                label="lk_error",
                track_count=track_count,
            ),
        )
        object.__setattr__(
            self,
            "fb_error",
            _normalize_track_errors(
                self.fb_error,
                label="fb_error",
                track_count=track_count,
            ),
        )
        object.__setattr__(
            self,
            "coverage",
            _normalize_optional_float(
                self.coverage,
                label="coverage",
                minimum=0.0,
                maximum=1.0,
            ),
        )
        object.__setattr__(
            self,
            "provenance",
            _freeze_mapping(self.provenance, label="provenance"),
        )
        object.__setattr__(self, "issues", _normalize_issues(self.issues))

    def valid_indices(self) -> tuple[int, ...]:
        return tuple(index for index, marker in enumerate(self.status) if marker == "valid")

    def to_data(self) -> dict[str, Any]:
        return {
            "schema_version": FEATURE_TRACK_SET_2D_SCHEMA,
            "source_frame_ref": _thaw_json(self.source_frame_ref),
            "target_frame_ref": _thaw_json(self.target_frame_ref),
            "source_space": self.source_space,
            "target_space": self.target_space,
            "source_size": list(self.source_size),
            "target_size": list(self.target_size),
            "track_ids": list(self.track_ids),
            "source_points": [list(point) for point in self.source_points],
            "target_points": [list(point) for point in self.target_points],
            "status": list(self.status),
            "lk_error": None if self.lk_error is None else list(self.lk_error),
            "fb_error": None if self.fb_error is None else list(self.fb_error),
            "coverage": self.coverage,
            "provenance": _thaw_json(self.provenance),
            "issues": [_thaw_json(issue) for issue in self.issues],
        }

    @classmethod
    def from_data(cls, value: Any) -> "FeatureTrackSet2D":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("FeatureTrackSet2D data must be a JSON object.")
        schema_version = str(value.get("schema_version") or "")
        if schema_version != FEATURE_TRACK_SET_2D_SCHEMA:
            raise ValueError(
                f"Unsupported FeatureTrackSet2D schema version: {schema_version!r}."
            )
        return cls(
            schema_version=schema_version,
            source_frame_ref=value.get("source_frame_ref"),
            target_frame_ref=value.get("target_frame_ref"),
            source_space=value.get("source_space"),
            target_space=value.get("target_space"),
            source_size=value.get("source_size"),
            target_size=value.get("target_size"),
            track_ids=tuple(value.get("track_ids") or ()),
            source_points=tuple(value.get("source_points") or ()),
            target_points=tuple(value.get("target_points") or ()),
            status=tuple(value.get("status") or ()),
            lk_error=(
                None
                if value.get("lk_error") is None
                else tuple(value.get("lk_error") or ())
            ),
            fb_error=(
                None
                if value.get("fb_error") is None
                else tuple(value.get("fb_error") or ())
            ),
            coverage=value.get("coverage"),
            provenance=value.get("provenance") or {},
            issues=tuple(value.get("issues") or ()),
        )


__all__ = [
    "FEATURE_TRACK_SET_2D_SCHEMA",
    "FRAME_TRANSFORM_2D_SCHEMA",
    "FeatureTrackSet2D",
    "FrameTransform2D",
    "Matrix3x3",
    "Point2D",
    "Size2D",
]
