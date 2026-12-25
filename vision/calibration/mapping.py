"""Serializable bounded chains of projective and optical pixel mappings.

No Qt, project lookup, mutable profile selection or hidden calibration state.
An optical step maps raw pixels to undistorted pixels with the same K.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import hashlib
import re
from typing import Any

import cv2
import numpy as np

from .contracts import CalibrationError, validate_intrinsics
from .geometry import check_undistortion_geometry, normalized_points


def _optics_digest(step):
    size, camera, distortion = validate_intrinsics(step["model"], step["image_size"], step["K"], step["D"])
    payload = {"model": step["model"], "image_size": size, "K": camera, "D": distortion}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _matrix(value):
    result = np.asarray(value, dtype=np.float64)
    if result.shape != (3, 3) or not np.isfinite(result).all() or abs(np.linalg.det(result)) < 1e-14:
        raise CalibrationError("Invalid invertible pixel transform")
    return result


def _project(points, matrix):
    homogeneous = np.column_stack((points, np.ones(len(points)))) @ matrix.T
    if np.any(np.abs(homogeneous[:, 2]) < 1e-12):
        raise CalibrationError("Pixel transform crosses its projective horizon")
    return homogeneous[:, :2] / homogeneous[:, 2:]


@dataclass(frozen=True)
class PixelMapping:
    """A frozen JSON chain, not a matrix approximation of lens distortion."""

    encoded: str

    def __post_init__(self):
        if not isinstance(self.encoded, str) or len(self.encoded) > 65536:
            raise CalibrationError("Pixel mapping exceeds its transport budget")
        value = json.loads(self.encoded)
        if not isinstance(value, list) or not 1 <= len(value) <= 64:
            raise CalibrationError("Pixel mapping needs 1–64 steps")
        for step in value:
            if not isinstance(step, dict):
                raise CalibrationError("Invalid pixel mapping step")
            if step.get("kind") == "matrix" and set(step) == {"kind", "matrix"}:
                _matrix(step["matrix"])
            elif step.get("kind") == "lens" and set(step) == {"kind", "model", "image_size", "K", "D", "inverse", "profile_digest", "optics_sha256"}:
                validate_intrinsics(step["model"], step["image_size"], step["K"], step["D"])
                if type(step["inverse"]) is not bool:
                    raise CalibrationError("Invalid lens mapping direction")
                if not isinstance(step["profile_digest"], str) or not re.fullmatch("[0-9a-f]{64}", step["profile_digest"]):
                    raise CalibrationError("Lens mapping needs an exact profile digest")
                if step["optics_sha256"] != _optics_digest(step):
                    raise CalibrationError("Lens mapping optical content digest mismatch")
                check_undistortion_geometry(step["model"], step["image_size"], step["K"], step["D"])
            else:
                raise CalibrationError("Unsupported pixel mapping step")

    @classmethod
    def from_steps(cls, steps):
        return cls(json.dumps(steps, sort_keys=True, separators=(",", ":"), allow_nan=False))

    @classmethod
    def from_matrix(cls, matrix):
        return cls.from_steps([{"kind": "matrix", "matrix": _matrix(matrix).tolist()}])

    @classmethod
    def lens(cls, profile):
        step = {"kind": "lens", "model": profile.model,
            "image_size": list(profile.image_size), "K": [list(row) for row in profile.K],
            "D": list(profile.D), "profile_digest": profile.digest, "inverse": False}
        # This detects content corruption. The profile digest is lineage;
        # the recipe owner validates the full profile and optical values.
        # Neither digest is a signature or trusted attestation.
        step["optics_sha256"] = _optics_digest(step)
        return cls.from_steps([step])

    def to_data(self):
        return {"schema": "screph.pixel-mapping.v1", "steps": json.loads(self.encoded)}

    @classmethod
    def from_data(cls, value):
        if not isinstance(value, dict) or set(value) != {"schema", "steps"} or value["schema"] != "screph.pixel-mapping.v1":
            raise CalibrationError("Invalid pixel mapping schema")
        return cls.from_steps(value["steps"])

    def then(self, following):
        if not isinstance(following, PixelMapping):
            following = self.from_matrix(following)
        return self.from_steps(json.loads(self.encoded) + json.loads(following.encoded))

    def inverted(self):
        steps = []
        for step in reversed(json.loads(self.encoded)):
            if step["kind"] == "matrix":
                step["matrix"] = np.linalg.inv(_matrix(step["matrix"])).tolist()
            else:
                step["inverse"] = not step["inverse"]
            steps.append(step)
        return self.from_steps(steps)

    @property
    def optical_digests(self):
        return tuple(step["profile_digest"] for step in json.loads(self.encoded) if step["kind"] == "lens")

    def map_points(self, points):
        array = np.asarray(points, dtype=np.float64)
        if not array.size:
            return array.copy()
        if array.shape[-1] != 2 or array.size > 8_000_000 or not np.isfinite(array).all():
            raise CalibrationError("Expected bounded finite 2D coordinates")
        shape = array.shape
        result = array.reshape(-1, 2).copy()
        for step in json.loads(self.encoded):
            if step["kind"] == "matrix":
                result = _project(result, _matrix(step["matrix"]))
                continue
            K, D = np.asarray(step["K"], np.float64), np.asarray(step["D"], np.float64)
            if not step["inverse"]:
                normalized = normalized_points(result, K, D, step["model"])
                result = _project(normalized, K)
            else:
                normalized = _project(result, np.linalg.inv(K))
                if step["model"] == "opencv_fisheye4":
                    result = cv2.fisheye.distortPoints(normalized.reshape(-1, 1, 2), K, D).reshape(-1, 2)
                else:
                    rays = np.column_stack((normalized, np.ones(len(normalized))))
                    result = cv2.projectPoints(rays, np.zeros(3), np.zeros(3), K, D)[0].reshape(-1, 2)
        if not np.isfinite(result).all() or np.any(np.abs(result) > 1e9):
            raise CalibrationError("Pixel mapping left its finite domain")
        return result.reshape(shape)

    def boundary(self, box, *, samples_per_edge=65):
        x1, y1, x2, y2 = (float(v) for v in box)
        if (not np.isfinite([x1, y1, x2, y2]).all() or x2 < x1 or y2 < y1
                or type(samples_per_edge) is not int or not 2 <= samples_per_edge <= 257):
            raise CalibrationError("Invalid bounded mapping boundary")
        t = np.linspace(0., 1., samples_per_edge)
        points = np.concatenate((np.column_stack((x1 + t*(x2-x1), np.full_like(t,y1))),
            np.column_stack((np.full_like(t,x2), y1 + t*(y2-y1))),
            np.column_stack((x2 - t*(x2-x1), np.full_like(t,y2))),
            np.column_stack((np.full_like(t,x1), y2 - t*(y2-y1)))))
        return self.map_points(points)

    def map_polyline(self, points, *, closed=False):
        """Sample straight input segments before the nonlinear transform."""
        values = np.asarray(points, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != 2 or not np.isfinite(values).all() or np.any(np.abs(values) > 1e9) or len(values) > 8192:
            raise CalibrationError("Expected a bounded finite polyline")
        if len(values) < 2:
            return self.map_points(values)
        pairs = list(zip(values[:-1], values[1:]))
        if closed and not np.array_equal(values[-1], values[0]):
            pairs.append((values[-1], values[0]))
        samples = []
        count = 0
        for left, right in pairs:
            steps = min(32, max(1, int(np.ceil(np.linalg.norm(right-left) / 4))))
            count += steps
            if count + (0 if closed else 1) > 8192:
                raise CalibrationError("Polyline sampling exceeds 8192 points")
            t = np.arange(steps, dtype=np.float64) / steps
            samples.append(left + t[:, None] * (right - left))
        if not closed:
            samples.append(values[-1:])
        return self.map_points(np.concatenate(samples))

    def warp(self, image, output_shape, *, interpolation=cv2.INTER_NEAREST, border_value=0):
        """Pull sampling; label masks retain nearest-neighbour semantics."""
        height, width = (int(v) for v in output_shape[:2])
        if height <= 0 or width <= 0 or not height*width <= 32_000_000:
            raise CalibrationError("Mapped raster exceeds 32 megapixels")
        inverse = self.inverted()
        # Chunk maps keep temporary coordinate allocations below a full 32 MP grid.
        output = np.empty((height, width) + image.shape[2:], dtype=image.dtype)
        for start in range(0, height, max(1, 262144//width)):
            end = min(height, start + max(1, 262144//width))
            y, x = np.mgrid[start:end, :width]
            source = inverse.map_points(np.stack((x, y), axis=-1)).astype(np.float32)
            output[start:end] = cv2.remap(image, source[..., 0], source[..., 1], interpolation,
                borderMode=cv2.BORDER_CONSTANT, borderValue=border_value)
        return output
