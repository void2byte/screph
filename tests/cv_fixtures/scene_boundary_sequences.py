from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class HardCutSceneFixture:
    fixture_id: str
    seed: int
    size: tuple[int, int]
    frames: tuple[np.ndarray, ...]
    boundary_frames: tuple[int, ...]
    scene_index_by_frame: tuple[int, ...]
    params: Mapping[str, Any]
    fixture_hash: str


def make_hard_cut_scene_fixture(
    *,
    size: tuple[int, int] = (96, 64),
    seed: int = 40_501,
    segment_lengths: tuple[int, ...] = (4, 4),
    scene_levels: tuple[int, ...] = (20, 235),
    texture_strength: int = 0,
) -> HardCutSceneFixture:
    """Generate stable scenes separated by exact first-frame hard cuts."""

    width, height = _validate_size(size)
    lengths = tuple(segment_lengths)
    levels = tuple(scene_levels)
    if len(lengths) < 2 or len(lengths) != len(levels):
        raise ValueError(
            "segment_lengths and scene_levels need the same 2+ length."
        )
    if any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 2
        for value in lengths
    ):
        raise ValueError("segment lengths must be integers >= 2.")
    if any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= 255
        for value in levels
    ):
        raise ValueError("scene levels must be integers inside 0..255.")
    if any(
        abs(left - right) < 32
        for left, right in zip(levels, levels[1:])
    ):
        raise ValueError(
            "adjacent hard-cut scene levels need at least 32 luma steps."
        )
    if (
        isinstance(texture_strength, bool)
        or not isinstance(texture_strength, int)
        or not 0 <= texture_strength <= 64
    ):
        raise ValueError("texture_strength must be an integer inside 0..64.")

    scene_images = tuple(
        _scene_image(
            width,
            height,
            seed=int(seed) + scene_index * 10_007,
            level=level,
            texture_strength=texture_strength,
        )
        for scene_index, level in enumerate(levels)
    )
    frames = tuple(
        np.array(scene_images[scene_index], copy=True)
        for scene_index, segment_length in enumerate(lengths)
        for _frame_index in range(segment_length)
    )
    scene_indexes = tuple(
        scene_index
        for scene_index, segment_length in enumerate(lengths)
        for _frame_index in range(segment_length)
    )
    boundary_frames = tuple(
        sum(lengths[:index])
        for index in range(1, len(lengths))
    )
    params = {
        "size": [width, height],
        "seed": int(seed),
        "segment_lengths": list(lengths),
        "scene_levels": list(levels),
        "texture_strength": texture_strength,
        "boundary_semantics": "first_frame_of_new_scene",
    }
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            params,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )
    for frame in frames:
        digest.update(np.ascontiguousarray(frame).tobytes())
    digest.update(
        json.dumps(boundary_frames, separators=(",", ":")).encode("ascii")
    )
    return HardCutSceneFixture(
        fixture_id=f"hard-cut-scenes-{int(seed)}",
        seed=int(seed),
        size=(width, height),
        frames=frames,
        boundary_frames=boundary_frames,
        scene_index_by_frame=scene_indexes,
        params=params,
        fixture_hash=digest.hexdigest(),
    )


def _validate_size(size: tuple[int, int]) -> tuple[int, int]:
    values = tuple(size)
    if (
        len(values) != 2
        or any(
            isinstance(value, bool) or not isinstance(value, int)
            for value in values
        )
    ):
        raise TypeError("size must contain two integers.")
    width, height = int(values[0]), int(values[1])
    if width < 32 or height < 24:
        raise ValueError("scene-boundary fixture size is too small.")
    return width, height


def _scene_image(
    width: int,
    height: int,
    *,
    seed: int,
    level: int,
    texture_strength: int,
) -> np.ndarray:
    if texture_strength:
        rng = np.random.default_rng(seed)
        noise = rng.integers(
            -texture_strength,
            texture_strength + 1,
            size=(height, width),
        )
        gray = np.clip(level + noise, 0, 255).astype(np.uint8)
        cv2.putText(
            gray,
            f"S{seed % 997}",
            (4, height - 6),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.35,
            int(min(255, max(0, 255 - level))),
            1,
            cv2.LINE_AA,
        )
    else:
        gray = np.full((height, width), level, dtype=np.uint8)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


__all__ = [
    "HardCutSceneFixture",
    "make_hard_cut_scene_fixture",
]
