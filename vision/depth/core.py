"""Bounded, lossless depth arrays independent of their display palette."""

from __future__ import annotations

import base64
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

SCHEMA = "screph.depth-map.v1"
MAX_SIDE = 4096
MAX_PIXELS = 16_777_216
MAX_PROVENANCE_BYTES = 65_536
_SEMANTICS_UNITS = {"relative_inverse_depth": "relative", "metric_depth": "m"}


def _shape(height: int, width: int) -> None:
    if not (1 <= height <= MAX_SIDE and 1 <= width <= MAX_SIDE and height * width <= MAX_PIXELS):
        raise ValueError("Depth dimensions exceed the supported bounds")


def _provenance(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Depth provenance must be a JSON object")
    try:
        encoded = json.dumps(value, allow_nan=False, sort_keys=True).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("Depth provenance must contain JSON-safe values") from exc
    if len(encoded) > MAX_PROVENANCE_BYTES:
        raise ValueError("Depth provenance is too large")
    return json.loads(encoded)


def _decode_b64(value: Any, expected_size: int) -> bytes:
    if not isinstance(value, str) or len(value) > 4 * ((expected_size + 2) // 3):
        raise ValueError("Invalid depth payload encoding")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("Invalid depth payload encoding") from exc
    if len(raw) != expected_size:
        raise ValueError("Depth payload byte count differs from its shape")
    return raw


@dataclass(frozen=True)
class DepthMap:
    values: np.ndarray
    valid_mask: np.ndarray
    semantics: str
    units: str
    provenance: dict[str, Any]

    def __post_init__(self) -> None:
        if self.semantics not in _SEMANTICS_UNITS or self.units != _SEMANTICS_UNITS[self.semantics]:
            raise ValueError("Depth semantics and units disagree")
        values = np.asarray(self.values)
        mask = np.asarray(self.valid_mask)
        if values.ndim != 2 or mask.shape != values.shape or mask.dtype != np.bool_:
            raise ValueError("Depth values and boolean valid mask must have the same 2D shape")
        _shape(*values.shape)
        if values.dtype != np.float32:
            raise ValueError("Depth values must be float32")
        if not np.isfinite(values[mask]).all():
            raise ValueError("Valid depth values must be finite")
        if self.semantics == "metric_depth" and np.any(values[mask] <= 0):
            raise ValueError("Valid metric depth must be positive")
        if self.semantics == "relative_inverse_depth" and np.any(values[mask] < 0):
            raise ValueError("Valid relative inverse depth must be nonnegative")
        canonical = np.array(values, dtype="<f4", order="C", copy=True)
        canonical[~mask] = 0
        canonical.setflags(write=False)
        valid = np.array(mask, dtype=np.bool_, order="C", copy=True)
        valid.setflags(write=False)
        object.__setattr__(self, "values", canonical)
        object.__setattr__(self, "valid_mask", valid)
        object.__setattr__(self, "provenance", _provenance(self.provenance))

    def to_payload(self) -> dict[str, Any]:
        values = self.values.tobytes(order="C")
        mask = np.packbits(self.valid_mask.reshape(-1), bitorder="little").tobytes()
        return {
            "schema": SCHEMA,
            "shape": list(self.values.shape),
            "semantics": self.semantics,
            "units": self.units,
            "encoding": "float32-le+bitmask-little-base64",
            "values": base64.b64encode(values).decode("ascii"),
            "valid_mask": base64.b64encode(mask).decode("ascii"),
            "values_sha256": hashlib.sha256(values).hexdigest(),
            "valid_mask_sha256": hashlib.sha256(mask).hexdigest(),
            "provenance": self.provenance,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "DepthMap":
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
            raise ValueError("Unsupported depth payload schema")
        if payload.get("encoding") != "float32-le+bitmask-little-base64":
            raise ValueError("Unsupported depth payload encoding")
        shape = payload.get("shape")
        if not isinstance(shape, list) or len(shape) != 2 or any(type(x) is not int for x in shape):
            raise ValueError("Invalid depth payload shape")
        height, width = shape
        _shape(height, width)
        count = height * width
        raw_values = _decode_b64(payload.get("values"), count * 4)
        raw_mask = _decode_b64(payload.get("valid_mask"), (count + 7) // 8)
        for key, raw in (("values_sha256", raw_values), ("valid_mask_sha256", raw_mask)):
            if payload.get(key) != hashlib.sha256(raw).hexdigest():
                raise ValueError(f"Depth payload {key} mismatch")
        if count % 8 and raw_mask[-1] & (0xFF << (count % 8)):
            raise ValueError("Depth payload has nonzero mask padding")
        values = np.frombuffer(raw_values, dtype="<f4").reshape(height, width)
        mask = np.unpackbits(np.frombuffer(raw_mask, dtype=np.uint8), bitorder="little")[:count]
        return cls(values, mask.reshape(height, width).astype(np.bool_), payload.get("semantics"), payload.get("units"), payload.get("provenance"))


def colourize_depth(
    depth: DepthMap,
    palette: str = "turbo",
    minimum: float | None = None,
    maximum: float | None = None,
) -> np.ndarray:
    """Return a BGR preview; the underlying float32 values are untouched."""
    if not isinstance(depth, DepthMap):
        raise TypeError("depth must be a DepthMap")
    palettes = {"turbo": cv2.COLORMAP_TURBO, "viridis": cv2.COLORMAP_VIRIDIS, "magma": cv2.COLORMAP_MAGMA, "gray": None}
    if palette not in palettes:
        raise ValueError("Unsupported depth palette")
    valid = depth.valid_mask
    pixels = depth.values[valid]
    if minimum is None:
        minimum = float(pixels.min()) if pixels.size else 0.0
    if maximum is None:
        maximum = float(pixels.max()) if pixels.size else 1.0
    if not (math.isfinite(minimum) and math.isfinite(maximum) and minimum <= maximum):
        raise ValueError("Invalid depth display range")
    scale = max(maximum - minimum, np.finfo(np.float32).eps)
    normalized = np.zeros(depth.values.shape, dtype=np.uint8)
    if pixels.size:
        normalized[valid] = np.rint(np.clip((pixels.astype(np.float64) - minimum) / scale, 0, 1) * 255).astype(np.uint8)
    preview = cv2.cvtColor(normalized, cv2.COLOR_GRAY2BGR) if palette == "gray" else cv2.applyColorMap(normalized, palettes[palette])
    preview[~valid] = 0
    return preview
