from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class AffineFixture2D:
    fixture_id: str
    seed: int
    size: tuple[int, int]
    source_image: np.ndarray
    target_image: np.ndarray
    matrix: np.ndarray
    inverse_matrix: np.ndarray
    valid_overlap_mask: np.ndarray
    source_corners: np.ndarray
    target_corners: np.ndarray
    params: Mapping[str, Any]
    fixture_hash: str


@dataclass(frozen=True, slots=True)
class MotionSequenceFixture:
    fixture_id: str
    seed: int
    size: tuple[int, int]
    frames: tuple[np.ndarray, ...]
    source_to_frame: tuple[np.ndarray, ...]
    fixture_hash: str


@dataclass(frozen=True, slots=True)
class BenchmarkRecord2D:
    fixture_id: str
    fixture_hash: str
    size: tuple[int, int]
    params_hash: str
    expected_error: float
    actual_error: float
    valid_decision: bool
    duration_ms: float

    def to_data(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "fixture_hash": self.fixture_hash,
            "size": list(self.size),
            "params_hash": self.params_hash,
            "expected_error": float(self.expected_error),
            "actual_error": float(self.actual_error),
            "valid_decision": bool(self.valid_decision),
            "duration_ms": float(self.duration_ms),
        }


def canonical_params_hash(params: Mapping[str, Any]) -> str:
    payload = json.dumps(
        dict(params),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def make_textured_image(
    *,
    size: tuple[int, int] = (128, 96),
    seed: int = 7301,
    bgr: bool = True,
) -> np.ndarray:
    width, height = _validate_size(size)
    rng = np.random.default_rng(int(seed))
    image = rng.integers(0, 28, size=(height, width), dtype=np.uint8)

    grid_x = max(width // 8, 8)
    grid_y = max(height // 6, 8)
    index = 0
    for y in range(grid_y // 2, height, grid_y):
        for x in range(grid_x // 2, width, grid_x):
            jitter_x = int(rng.integers(-2, 3))
            jitter_y = int(rng.integers(-2, 3))
            center = (
                min(max(x + jitter_x, 2), width - 3),
                min(max(y + jitter_y, 2), height - 3),
            )
            intensity = int(90 + (index * 37) % 160)
            if index % 3 == 0:
                cv2.circle(image, center, 2 + index % 4, intensity, -1)
            elif index % 3 == 1:
                radius = 2 + index % 3
                cv2.rectangle(
                    image,
                    (center[0] - radius, center[1] - radius),
                    (center[0] + radius + 1, center[1] + radius),
                    intensity,
                    -1,
                )
            else:
                cv2.line(
                    image,
                    (center[0] - 3, center[1] - 2),
                    (center[0] + 4, center[1] + 3),
                    intensity,
                    2,
                )
            index += 1

    cv2.putText(
        image,
        f"S{int(seed) % 997}",
        (max(3, width // 12), max(14, height - 9)),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(min(width, height) / 180.0, 0.35),
        235,
        1,
        cv2.LINE_AA,
    )
    return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if bgr else image


def make_low_texture_image(
    *,
    size: tuple[int, int] = (128, 96),
    value: int = 127,
    bgr: bool = True,
) -> np.ndarray:
    width, height = _validate_size(size)
    normalized_value = min(max(int(value), 0), 255)
    image = np.full((height, width), normalized_value, dtype=np.uint8)
    return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if bgr else image


def make_affine_fixture(
    *,
    model: str = "translation",
    size: tuple[int, int] = (128, 96),
    seed: int = 7301,
    tx: float = 7.0,
    ty: float = -4.0,
    angle_deg: float = 0.0,
    scale: float = 1.0,
    shear_x: float = 0.0,
    bgr: bool = True,
) -> AffineFixture2D:
    width, height = _validate_size(size)
    source = make_textured_image(size=size, seed=seed, bgr=bgr)
    matrix = _source_to_target_matrix(
        model=model,
        size=size,
        tx=tx,
        ty=ty,
        angle_deg=angle_deg,
        scale=scale,
        shear_x=shear_x,
    )
    target = cv2.warpAffine(
        source,
        matrix[:2],
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    source_mask = np.full((height, width), 255, dtype=np.uint8)
    valid_overlap = cv2.warpAffine(
        source_mask,
        matrix[:2],
        (width, height),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    source_corners = np.asarray(
        ((0.0, 0.0), (width - 1.0, 0.0), (width - 1.0, height - 1.0), (0.0, height - 1.0)),
        dtype=np.float64,
    )
    target_corners = _map_points(source_corners, matrix)
    params = {
        "model": str(model),
        "size": [width, height],
        "seed": int(seed),
        "tx": float(tx),
        "ty": float(ty),
        "angle_deg": float(angle_deg),
        "scale": float(scale),
        "shear_x": float(shear_x),
        "bgr": bool(bgr),
    }
    fixture_hash = _fixture_hash(source, target, matrix, params)
    return AffineFixture2D(
        fixture_id=f"affine-{model}-{seed}",
        seed=int(seed),
        size=(width, height),
        source_image=source,
        target_image=target,
        matrix=matrix,
        inverse_matrix=np.linalg.inv(matrix),
        valid_overlap_mask=valid_overlap,
        source_corners=source_corners,
        target_corners=target_corners,
        params=params,
        fixture_hash=fixture_hash,
    )


def make_partial_occlusion_fixture(
    *,
    size: tuple[int, int] = (128, 96),
    seed: int = 7301,
    tx: float = 7.0,
    ty: float = -4.0,
) -> AffineFixture2D:
    base = make_affine_fixture(size=size, seed=seed, tx=tx, ty=ty)
    width, height = base.size
    target = np.array(base.target_image, copy=True)
    cv2.rectangle(
        target,
        (width // 2, height // 4),
        (width - 1, height // 2),
        (0, 0, 0),
        -1,
    )
    params = {**dict(base.params), "occlusion": [width // 2, height // 4, width, height // 2]}
    return AffineFixture2D(
        fixture_id=f"partial-occlusion-{seed}",
        seed=base.seed,
        size=base.size,
        source_image=base.source_image,
        target_image=target,
        matrix=base.matrix,
        inverse_matrix=base.inverse_matrix,
        valid_overlap_mask=base.valid_overlap_mask,
        source_corners=base.source_corners,
        target_corners=base.target_corners,
        params=params,
        fixture_hash=_fixture_hash(base.source_image, target, base.matrix, params),
    )


def make_excessive_transform_fixture(
    *,
    size: tuple[int, int] = (128, 96),
    seed: int = 7301,
) -> AffineFixture2D:
    width, height = _validate_size(size)
    return make_affine_fixture(
        size=(width, height),
        seed=seed,
        tx=width * 0.9,
        ty=height * 0.7,
        angle_deg=22.0,
        model="affine",
        shear_x=0.12,
    )


def make_motion_sequence(
    *,
    frame_count: int = 6,
    size: tuple[int, int] = (128, 96),
    seed: int = 7301,
    dx_per_frame: float = 1.75,
    dy_per_frame: float = -0.8,
    angle_per_frame_deg: float = 0.35,
) -> MotionSequenceFixture:
    if int(frame_count) <= 0:
        raise ValueError("frame_count must be positive.")
    width, height = _validate_size(size)
    source = make_textured_image(size=size, seed=seed, bgr=True)
    frames: list[np.ndarray] = []
    transforms: list[np.ndarray] = []
    for index in range(int(frame_count)):
        matrix = _source_to_target_matrix(
            model="euclidean",
            size=size,
            tx=float(index) * float(dx_per_frame),
            ty=float(index) * float(dy_per_frame),
            angle_deg=float(index) * float(angle_per_frame_deg),
            scale=1.0,
            shear_x=0.0,
        )
        frame = cv2.warpAffine(
            source,
            matrix[:2],
            (width, height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        frames.append(frame)
        transforms.append(matrix)
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(source).tobytes())
    for frame, matrix in zip(frames, transforms):
        digest.update(np.ascontiguousarray(frame).tobytes())
        digest.update(np.ascontiguousarray(matrix).tobytes())
    return MotionSequenceFixture(
        fixture_id=f"motion-sequence-{seed}-{frame_count}",
        seed=int(seed),
        size=(width, height),
        frames=tuple(frames),
        source_to_frame=tuple(transforms),
        fixture_hash=digest.hexdigest(),
    )


def _source_to_target_matrix(
    *,
    model: str,
    size: tuple[int, int],
    tx: float,
    ty: float,
    angle_deg: float,
    scale: float,
    shear_x: float,
) -> np.ndarray:
    width, height = _validate_size(size)
    model_key = str(model or "").strip().lower()
    if model_key not in {"translation", "euclidean", "similarity", "affine"}:
        raise ValueError(f"Unsupported fixture transform model: {model!r}.")
    if model_key == "translation":
        angle_deg = 0.0
        scale = 1.0
        shear_x = 0.0
    elif model_key == "euclidean":
        scale = 1.0
        shear_x = 0.0
    elif model_key == "similarity":
        shear_x = 0.0

    rotation = cv2.getRotationMatrix2D(
        ((width - 1.0) / 2.0, (height - 1.0) / 2.0),
        float(angle_deg),
        float(scale),
    )
    matrix = np.vstack((rotation, np.asarray((0.0, 0.0, 1.0), dtype=np.float64)))
    if model_key == "affine" and float(shear_x) != 0.0:
        center_y = (height - 1.0) / 2.0
        shear = np.asarray(
            (
                (1.0, float(shear_x), -float(shear_x) * center_y),
                (0.0, 1.0, 0.0),
                (0.0, 0.0, 1.0),
            ),
            dtype=np.float64,
        )
        matrix = shear @ matrix
    matrix[0, 2] += float(tx)
    matrix[1, 2] += float(ty)
    return matrix.astype(np.float64, copy=False)


def _map_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homogeneous = np.concatenate(
        (points.astype(np.float64), np.ones((len(points), 1), dtype=np.float64)),
        axis=1,
    )
    mapped = (matrix @ homogeneous.T).T
    return mapped[:, :2] / mapped[:, 2:3]


def _fixture_hash(
    source: np.ndarray,
    target: np.ndarray,
    matrix: np.ndarray,
    params: Mapping[str, Any],
) -> str:
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(source).tobytes())
    digest.update(np.ascontiguousarray(target).tobytes())
    digest.update(np.ascontiguousarray(matrix, dtype=np.float64).tobytes())
    digest.update(canonical_params_hash(params).encode("ascii"))
    return digest.hexdigest()


def _validate_size(size: tuple[int, int]) -> tuple[int, int]:
    if len(tuple(size)) != 2:
        raise ValueError("size must be a (width, height) pair.")
    width, height = (int(size[0]), int(size[1]))
    if width <= 0 or height <= 0:
        raise ValueError("size values must be positive.")
    return width, height


__all__ = [
    "AffineFixture2D",
    "BenchmarkRecord2D",
    "MotionSequenceFixture",
    "canonical_params_hash",
    "make_affine_fixture",
    "make_excessive_transform_fixture",
    "make_low_texture_image",
    "make_motion_sequence",
    "make_partial_occlusion_fixture",
    "make_textured_image",
]
