from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np


SCREEN_PX = "screen_px"
IMAGE_PX = "image_px"
ROI_PX = "roi_px"
CAPTURE_FRAME_PX = "capture_frame_px"
WORLD_MM = "world_mm"


@dataclass(frozen=True)
class SpatialContract:
    mm_per_pixel: float | None = None
    world_transform: tuple[tuple[float, float, float], ...] = ()
    source_space: str = IMAGE_PX
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        mm_per_pixel = self.mm_per_pixel
        if mm_per_pixel is not None:
            mm_per_pixel = _positive_float_or_none(mm_per_pixel)
        object.__setattr__(self, "mm_per_pixel", mm_per_pixel)
        object.__setattr__(self, "world_transform", _matrix(self.world_transform))
        source_space = str(self.source_space or "").strip()
        if not source_space:
            raise ValueError("Spatial contract source_space is required.")
        object.__setattr__(self, "source_space", source_space)
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    def with_overrides(self, payload: dict[str, Any]) -> "SpatialContract":
        if not isinstance(payload, dict):
            raise TypeError("Spatial contract override must be an object.")
        return SpatialContract(
            mm_per_pixel=(
                _positive_float_or_none(payload.get("mm_per_pixel"))
                if "mm_per_pixel" in payload
                else self.mm_per_pixel
            ),
            world_transform=(
                _matrix(payload.get("world_transform") or payload.get("transform"))
                if "world_transform" in payload or "transform" in payload
                else self.world_transform
            ),
            source_space=str(payload.get("source_space") or self.source_space),
            metadata={
                **dict(self.metadata or {}),
                **dict(payload.get("metadata", {}) or {}),
            },
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "SpatialContract":
        if not isinstance(payload, dict):
            return cls()
        transform = payload.get("world_transform") or payload.get("transform") or ()
        return cls(
            mm_per_pixel=_positive_float_or_none(payload.get("mm_per_pixel")),
            world_transform=_matrix(transform),
            source_space=str(payload.get("source_space") or IMAGE_PX),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def has_world_units(self) -> bool:
        return (
            self.mm_per_pixel is not None
            and float(self.mm_per_pixel) > 0.0
        ) or bool(self.world_transform)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_space": self.source_space,
        }
        if self.mm_per_pixel is not None:
            payload["mm_per_pixel"] = float(self.mm_per_pixel)
        if self.world_transform:
            payload["world_transform"] = [
                [float(value) for value in row] for row in self.world_transform
            ]
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


def _positive_float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise ValueError("mm_per_pixel must be a positive finite number.")
    return numeric


def _matrix(value: Any) -> tuple[tuple[float, float, float], ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)) and not value:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("world_transform must be a 3x3 numeric matrix.")
    rows: list[tuple[float, float, float]] = []
    for row in value:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError("world_transform must be a 3x3 numeric matrix.")
        numeric_row = tuple(float(item) for item in row)
        if not all(math.isfinite(item) for item in numeric_row):
            raise ValueError("world_transform values must be finite.")
        rows.append(numeric_row)
    if len(rows) != 3:
        raise ValueError("world_transform must be a 3x3 numeric matrix.")
    if abs(float(np.linalg.det(np.asarray(rows, dtype=np.float64)))) < 1e-12:
        raise ValueError("world_transform must be invertible.")
    return tuple(rows)
