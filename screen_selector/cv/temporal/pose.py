"""Versioned calibrated camera-pose contracts for temporal CV."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from numbers import Integral
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np


CAMERA_POSE_SE3_SCHEMA = "screph.camera_pose_se3.v1"
_LAST_ROW = np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float64)


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _freeze_json(item)
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json(item) for item in value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Camera pose metadata floats must be finite.")
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError("Camera pose metadata must be JSON-safe.")


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _thaw_json(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


def _normalize_frame_ref(value: object, *, label: str) -> object:
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            raise ValueError(f"{label} must not be empty.")
        return normalized
    if not isinstance(value, Mapping) or not value:
        raise ValueError(f"{label} must be a non-empty frame reference.")
    try:
        json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be JSON-safe.") from exc
    return _freeze_json(value)


@dataclass(frozen=True, slots=True, kw_only=True)
class CameraPoseSE3:
    """Current-camera pose in one explicit segment-origin camera frame."""

    matrix: tuple[
        tuple[float, float, float, float],
        tuple[float, float, float, float],
        tuple[float, float, float, float],
        tuple[float, float, float, float],
    ]
    source_frame_ref: str | Mapping[str, Any]
    target_frame_ref: str | Mapping[str, Any]
    calibration_ref: str
    valid: bool
    inlier_count: int = 0
    sample_count: int = 0
    residual: float | None = None
    quality: Mapping[str, Any] = field(default_factory=dict)
    pose_kind: str = "camera_pose_se3"
    direction: str = "current_camera_to_origin_camera"
    source_space: str = "camera_frame"
    target_space: str = "vo_origin_frame"
    translation_unit: str = "unit_step"
    rotation_unit: str = "rad"
    scale_status: str = "unit_step_unscaled"
    frame_convention: str = "current_camera_to_segment_origin_camera"
    schema_version: str = CAMERA_POSE_SE3_SCHEMA

    def __post_init__(self) -> None:
        exact_values = {
            "schema_version": CAMERA_POSE_SE3_SCHEMA,
            "pose_kind": "camera_pose_se3",
            "direction": "current_camera_to_origin_camera",
            "source_space": "camera_frame",
            "target_space": "vo_origin_frame",
            "translation_unit": "unit_step",
            "rotation_unit": "rad",
            "scale_status": "unit_step_unscaled",
            "frame_convention": (
                "current_camera_to_segment_origin_camera"
            ),
        }
        for name, expected in exact_values.items():
            actual = str(getattr(self, name) or "").strip()
            if actual != expected:
                raise ValueError(
                    f"CameraPoseSE3 {name} must be {expected!r}."
                )
            object.__setattr__(self, name, expected)
        calibration_ref = str(self.calibration_ref or "").strip()
        if not calibration_ref:
            raise ValueError("CameraPoseSE3 requires calibration_ref.")
        if not isinstance(self.valid, bool):
            raise TypeError("CameraPoseSE3 valid must be a boolean.")
        try:
            matrix = tuple(
                tuple(float(item) for item in row)
                for row in self.matrix
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError(
                "CameraPoseSE3 matrix must contain numeric values."
            ) from exc
        if len(matrix) != 4 or any(len(row) != 4 for row in matrix):
            raise ValueError("CameraPoseSE3 matrix must be exactly 4x4.")
        matrix_array = np.asarray(matrix, dtype=np.float64)
        if not np.all(np.isfinite(matrix_array)):
            raise ValueError("CameraPoseSE3 matrix must be finite.")
        if not np.allclose(
            matrix_array[3],
            _LAST_ROW,
            rtol=0.0,
            atol=1e-9,
        ):
            raise ValueError(
                "CameraPoseSE3 matrix must end with [0, 0, 0, 1]."
            )
        rotation = matrix_array[:3, :3]
        if not np.allclose(
            rotation.T @ rotation,
            np.eye(3, dtype=np.float64),
            rtol=0.0,
            atol=1e-6,
        ) or not math.isclose(
            float(np.linalg.det(rotation)),
            1.0,
            rel_tol=0.0,
            abs_tol=1e-6,
        ):
            raise ValueError(
                "CameraPoseSE3 rotation must be a proper orthonormal matrix."
            )
        if (
            isinstance(self.inlier_count, bool)
            or isinstance(self.sample_count, bool)
            or not isinstance(self.inlier_count, Integral)
            or not isinstance(self.sample_count, Integral)
        ):
            raise TypeError(
                "CameraPoseSE3 inlier/sample counts must be integers."
            )
        inlier_count = int(self.inlier_count)
        sample_count = int(self.sample_count)
        if (
            inlier_count < 0
            or sample_count < 0
            or inlier_count > sample_count
        ):
            raise ValueError("CameraPoseSE3 inlier/sample counts are invalid.")
        residual = None if self.residual is None else float(self.residual)
        if (
            residual is not None
            and (not math.isfinite(residual) or residual < 0.0)
        ):
            raise ValueError(
                "CameraPoseSE3 residual must be finite and non-negative."
            )
        object.__setattr__(self, "matrix", matrix)
        object.__setattr__(
            self,
            "source_frame_ref",
            _normalize_frame_ref(
                self.source_frame_ref,
                label="source_frame_ref",
            ),
        )
        object.__setattr__(
            self,
            "target_frame_ref",
            _normalize_frame_ref(
                self.target_frame_ref,
                label="target_frame_ref",
            ),
        )
        object.__setattr__(self, "calibration_ref", calibration_ref)
        object.__setattr__(self, "inlier_count", inlier_count)
        object.__setattr__(self, "sample_count", sample_count)
        object.__setattr__(self, "residual", residual)
        object.__setattr__(self, "quality", _freeze_json(self.quality))

    def normalized_matrix(self) -> np.ndarray:
        matrix = np.asarray(self.matrix, dtype=np.float64).copy()
        matrix.setflags(write=False)
        return matrix

    def to_data(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "pose_kind": self.pose_kind,
            "matrix": [list(row) for row in self.matrix],
            "direction": self.direction,
            "source_space": self.source_space,
            "target_space": self.target_space,
            "source_frame_ref": _thaw_json(self.source_frame_ref),
            "target_frame_ref": _thaw_json(self.target_frame_ref),
            "translation_unit": self.translation_unit,
            "rotation_unit": self.rotation_unit,
            "scale_status": self.scale_status,
            "frame_convention": self.frame_convention,
            "calibration_ref": self.calibration_ref,
            "valid": self.valid,
            "inlier_count": self.inlier_count,
            "sample_count": self.sample_count,
            "residual": self.residual,
            "quality": _thaw_json(self.quality),
        }

    @classmethod
    def from_data(cls, value: object) -> "CameraPoseSE3":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("CameraPoseSE3 data must be a JSON object.")
        return cls(
            schema_version=str(value.get("schema_version") or ""),
            pose_kind=str(value.get("pose_kind") or ""),
            matrix=value.get("matrix"),
            direction=str(value.get("direction") or ""),
            source_space=str(value.get("source_space") or ""),
            target_space=str(value.get("target_space") or ""),
            source_frame_ref=value.get("source_frame_ref"),
            target_frame_ref=value.get("target_frame_ref"),
            translation_unit=str(value.get("translation_unit") or ""),
            rotation_unit=str(value.get("rotation_unit") or ""),
            scale_status=str(value.get("scale_status") or ""),
            frame_convention=str(value.get("frame_convention") or ""),
            calibration_ref=str(value.get("calibration_ref") or ""),
            valid=value.get("valid"),
            inlier_count=value.get("inlier_count", 0),
            sample_count=value.get("sample_count", 0),
            residual=value.get("residual"),
            quality=value.get("quality") or {},
        )


__all__ = ["CAMERA_POSE_SE3_SCHEMA", "CameraPoseSE3"]
