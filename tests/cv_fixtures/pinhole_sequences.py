from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class PinholePointSpriteFixture:
    fixture_id: str
    seed: int
    size: tuple[int, int]
    frames: tuple[np.ndarray, np.ndarray]
    current_from_origin: np.ndarray
    origin_from_current_unit_step: np.ndarray
    calibration: Mapping[str, float | int]
    params: Mapping[str, Any]
    visible_point_count: int
    fixture_hash: str


def make_pinhole_point_sprite_fixture(
    *,
    size: tuple[int, int] = (320, 240),
    seed: int = 40_401,
    fx: float = 280.0,
    fy: float = 280.0,
    cx: float = 160.0,
    cy: float = 120.0,
    yaw_deg: float = 0.0,
    tx: float = 0.2,
    ty: float = 0.01,
    tz: float = 0.02,
    depth_min: float = 3.5,
    depth_max: float = 12.0,
    sprite_spacing: int = 18,
    sprite_size: int = 11,
) -> PinholePointSpriteFixture:
    """Render deterministic non-planar point sprites through a pinhole pair."""

    width, height = _validate_size(size)
    finite_values = {
        "fx": float(fx),
        "fy": float(fy),
        "cx": float(cx),
        "cy": float(cy),
        "yaw_deg": float(yaw_deg),
        "tx": float(tx),
        "ty": float(ty),
        "tz": float(tz),
        "depth_min": float(depth_min),
        "depth_max": float(depth_max),
    }
    if any(not math.isfinite(value) for value in finite_values.values()):
        raise ValueError("pinhole fixture parameters must be finite.")
    if fx <= 0.0 or fy <= 0.0:
        raise ValueError("pinhole focal lengths must be positive.")
    if not 0.0 <= cx < width or not 0.0 <= cy < height:
        raise ValueError("pinhole principal point must be inside the frame.")
    if depth_min <= 0.0 or depth_max <= depth_min:
        raise ValueError("pinhole depth bounds are invalid.")
    if sprite_spacing < 12:
        raise ValueError("sprite_spacing must be at least 12 pixels.")
    if sprite_size < 5 or sprite_size % 2 == 0:
        raise ValueError("sprite_size must be an odd integer >= 5.")
    translation = np.asarray((tx, ty, tz), dtype=np.float64)
    translation_norm = float(np.linalg.norm(translation))
    if translation_norm <= 1e-12:
        raise ValueError("pinhole fixture requires non-zero translation.")

    intrinsics = np.asarray(
        ((fx, 0.0, cx), (0.0, fy, cy), (0.0, 0.0, 1.0)),
        dtype=np.float64,
    )
    yaw = math.radians(float(yaw_deg))
    rotation = np.asarray(
        (
            (math.cos(yaw), 0.0, math.sin(yaw)),
            (0.0, 1.0, 0.0),
            (-math.sin(yaw), 0.0, math.cos(yaw)),
        ),
        dtype=np.float64,
    )
    margin = max(16, sprite_size)
    source_pixels = np.asarray(
        tuple(
            (float(x), float(y))
            for y in range(margin, height - margin, sprite_spacing)
            for x in range(margin, width - margin, sprite_spacing)
        ),
        dtype=np.float64,
    )
    if len(source_pixels) < 32:
        raise ValueError("pinhole fixture geometry yields too few sprites.")
    rng = np.random.default_rng(int(seed))
    depths = rng.uniform(depth_min, depth_max, len(source_pixels))
    source_points = np.column_stack(
        (
            (source_pixels[:, 0] - cx) * depths / fx,
            (source_pixels[:, 1] - cy) * depths / fy,
            depths,
        )
    )
    target_points = (
        rotation @ source_points.T
    ).T + translation
    target_pixels = _project_points(target_points, intrinsics)
    render_margin = sprite_size // 2 + 4
    visible = (
        (target_points[:, 2] > 0.0)
        & (target_pixels[:, 0] >= render_margin)
        & (target_pixels[:, 0] < width - render_margin)
        & (target_pixels[:, 1] >= render_margin)
        & (target_pixels[:, 1] < height - render_margin)
    )
    source_pixels = source_pixels[visible]
    target_pixels = target_pixels[visible]
    if len(source_pixels) < 32:
        raise ValueError("pinhole motion leaves too few visible sprites.")

    source_image = np.full((height, width), 16, dtype=np.uint8)
    target_image = np.full((height, width), 16, dtype=np.uint8)
    for index, (source_pixel, target_pixel) in enumerate(
        zip(source_pixels, target_pixels)
    ):
        patch_rng = np.random.default_rng(int(seed) * 10 + index)
        patch = (
            patch_rng.integers(
                0,
                2,
                size=(sprite_size, sprite_size),
            )
            * 210
            + 25
        ).astype(np.uint8)
        _place_subpixel_patch(source_image, source_pixel, patch)
        _place_subpixel_patch(target_image, target_pixel, patch)

    current_from_origin = np.eye(4, dtype=np.float64)
    current_from_origin[:3, :3] = rotation
    current_from_origin[:3, 3] = translation
    origin_from_current_unit_step = np.eye(4, dtype=np.float64)
    origin_from_current_unit_step[:3, :3] = rotation.T
    origin_from_current_unit_step[:3, 3] = (
        -rotation.T @ (translation / translation_norm)
    )
    calibration = {
        "calibration_width": width,
        "calibration_height": height,
        "fx": float(fx),
        "fy": float(fy),
        "cx": float(cx),
        "cy": float(cy),
        "k1": 0.0,
        "k2": 0.0,
        "p1": 0.0,
        "p2": 0.0,
        "k3": 0.0,
    }
    params = {
        "size": [width, height],
        "seed": int(seed),
        "fx": float(fx),
        "fy": float(fy),
        "cx": float(cx),
        "cy": float(cy),
        "yaw_deg": float(yaw_deg),
        "tx": float(tx),
        "ty": float(ty),
        "tz": float(tz),
        "depth_min": float(depth_min),
        "depth_max": float(depth_max),
        "sprite_spacing": int(sprite_spacing),
        "sprite_size": int(sprite_size),
    }
    frames = (
        cv2.cvtColor(source_image, cv2.COLOR_GRAY2BGR),
        cv2.cvtColor(target_image, cv2.COLOR_GRAY2BGR),
    )
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            params,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )
    for frame in frames:
        digest.update(np.ascontiguousarray(frame).tobytes())
    digest.update(np.ascontiguousarray(current_from_origin).tobytes())
    digest.update(
        np.ascontiguousarray(origin_from_current_unit_step).tobytes()
    )
    return PinholePointSpriteFixture(
        fixture_id=f"pinhole-point-sprites-{int(seed)}",
        seed=int(seed),
        size=(width, height),
        frames=frames,
        current_from_origin=current_from_origin,
        origin_from_current_unit_step=origin_from_current_unit_step,
        calibration=calibration,
        params=params,
        visible_point_count=len(source_pixels),
        fixture_hash=digest.hexdigest(),
    )


def _validate_size(size: tuple[int, int]) -> tuple[int, int]:
    if (
        len(tuple(size)) != 2
        or any(
            isinstance(item, bool) or not isinstance(item, int)
            for item in tuple(size)
        )
    ):
        raise TypeError("size must contain two integers.")
    width, height = int(size[0]), int(size[1])
    if width < 64 or height < 48:
        raise ValueError("pinhole fixture size is too small.")
    return width, height


def _project_points(
    points: np.ndarray,
    intrinsics: np.ndarray,
) -> np.ndarray:
    homogeneous = (intrinsics @ points.T).T
    return homogeneous[:, :2] / homogeneous[:, 2:3]


def _place_subpixel_patch(
    image: np.ndarray,
    center: np.ndarray,
    patch: np.ndarray,
) -> None:
    patch_size = int(patch.shape[0])
    padding = 2
    canvas_size = patch_size + 2 * padding
    canvas = np.zeros((canvas_size, canvas_size), dtype=np.uint8)
    canvas[
        padding : padding + patch_size,
        padding : padding + patch_size,
    ] = patch
    rounded = np.rint(center).astype(int)
    fraction = np.asarray(center, dtype=np.float64) - rounded
    shifted = cv2.warpAffine(
        canvas,
        np.asarray(
            ((1.0, 0.0, fraction[0]), (0.0, 1.0, fraction[1])),
            dtype=np.float64,
        ),
        (canvas_size, canvas_size),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    half = canvas_size // 2
    x, y = int(rounded[0]), int(rounded[1])
    roi = image[
        y - half : y + half + 1,
        x - half : x + half + 1,
    ]
    if roi.shape != shifted.shape:
        raise ValueError("pinhole sprite escaped its validated frame bounds.")
    np.maximum(roi, shifted, out=roi)


__all__ = [
    "PinholePointSpriteFixture",
    "make_pinhole_point_sprite_fixture",
]
