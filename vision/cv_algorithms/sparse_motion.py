"""Qt-free sparse tracking, robust global motion and forward image warping."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping

import cv2
import numpy as np

from screen_selector.cv.artifacts_2d import FeatureTrackSet2D, FrameTransform2D


@dataclass(frozen=True, slots=True)
class SparseTrackParams:
    max_corners: int = 400
    quality_level: float = 0.01
    min_distance: float = 7.0
    block_size: int = 7
    window_size: int = 21
    pyramid_levels: int = 3
    criteria_iterations: int = 30
    criteria_epsilon: float = 0.01
    max_lk_error: float = 30.0
    max_fb_error: float = 1.0
    source_frame_ref: Any = "previous"
    target_frame_ref: Any = "current"
    source_space: str = "frame_px"
    target_space: str = "frame_px"


@dataclass(frozen=True, slots=True)
class GlobalMotionParams:
    min_tracks: int = 12
    min_inliers: int = 8
    min_inlier_ratio: float = 0.5
    ransac_reproj_threshold: float = 2.0
    max_rotation_deg: float = 12.0
    min_scale: float = 0.85
    max_scale: float = 1.15
    min_overlap_ratio: float = 0.7


def _value(params: Mapping[str, Any] | object, name: str, default: Any) -> Any:
    if isinstance(params, Mapping):
        return params.get(name, default)
    return getattr(params, name, default)


def _track_params(params: SparseTrackParams | Mapping[str, Any] | None) -> SparseTrackParams:
    source = params or {}
    result = SparseTrackParams(
        max_corners=int(_value(source, "max_corners", 400)),
        quality_level=float(_value(source, "quality_level", 0.01)),
        min_distance=float(_value(source, "min_distance", 7.0)),
        block_size=int(_value(source, "block_size", 7)),
        window_size=int(_value(source, "window_size", 21)),
        pyramid_levels=int(_value(source, "pyramid_levels", 3)),
        criteria_iterations=int(_value(source, "criteria_iterations", 30)),
        criteria_epsilon=float(_value(source, "criteria_epsilon", 0.01)),
        max_lk_error=float(_value(source, "max_lk_error", 30.0)),
        max_fb_error=float(_value(source, "max_fb_error", 1.0)),
        source_frame_ref=_value(source, "source_frame_ref", "previous"),
        target_frame_ref=_value(source, "target_frame_ref", "current"),
        source_space=str(_value(source, "source_space", "frame_px")),
        target_space=str(_value(source, "target_space", "frame_px")),
    )
    if result.max_corners <= 0:
        raise ValueError("max_corners must be positive")
    if not 0 < result.quality_level <= 1:
        raise ValueError("quality_level must be in (0, 1]")
    if result.min_distance < 0:
        raise ValueError("min_distance must be non-negative")
    for name in ("block_size", "window_size"):
        value = getattr(result, name)
        if value < 3 or value % 2 == 0:
            raise ValueError(f"{name} must be an odd integer >= 3")
    if result.pyramid_levels < 0 or result.criteria_iterations <= 0:
        raise ValueError("LK pyramid/criteria parameters are invalid")
    if result.criteria_epsilon <= 0 or result.max_lk_error < 0 or result.max_fb_error < 0:
        raise ValueError("LK error/epsilon parameters are invalid")
    return result


def _motion_params(params: GlobalMotionParams | Mapping[str, Any] | None) -> GlobalMotionParams:
    source = params or {}
    result = GlobalMotionParams(
        min_tracks=int(_value(source, "min_tracks", 12)),
        min_inliers=int(_value(source, "min_inliers", 8)),
        min_inlier_ratio=float(_value(source, "min_inlier_ratio", 0.5)),
        ransac_reproj_threshold=float(_value(source, "ransac_reproj_threshold", 2.0)),
        max_rotation_deg=float(_value(source, "max_rotation_deg", 12.0)),
        min_scale=float(_value(source, "min_scale", 0.85)),
        max_scale=float(_value(source, "max_scale", 1.15)),
        min_overlap_ratio=float(_value(source, "min_overlap_ratio", 0.7)),
    )
    if result.min_tracks < 2 or result.min_inliers < 2:
        raise ValueError("min_tracks and min_inliers must be >= 2")
    if not 0 < result.min_inlier_ratio <= 1:
        raise ValueError("min_inlier_ratio must be in (0, 1]")
    if result.ransac_reproj_threshold <= 0 or result.max_rotation_deg <= 0:
        raise ValueError("RANSAC threshold and rotation bound must be positive")
    if not 0 < result.min_scale <= result.max_scale:
        raise ValueError("scale bounds are invalid")
    if not 0 < result.min_overlap_ratio <= 1:
        raise ValueError("min_overlap_ratio must be in (0, 1]")
    return result


def _gray_u8(image: np.ndarray, label: str) -> np.ndarray:
    array = np.asarray(image)
    if array.size == 0 or array.ndim not in (2, 3):
        raise ValueError(f"{label} must be a non-empty grayscale/BGR image")
    if array.ndim == 3:
        if array.shape[2] == 3:
            array = cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)
        elif array.shape[2] == 4:
            array = cv2.cvtColor(array, cv2.COLOR_BGRA2GRAY)
        else:
            raise ValueError(f"{label} channel count is unsupported")
    if array.dtype != np.uint8:
        finite = np.asarray(array, dtype=np.float32)
        if not np.all(np.isfinite(finite)):
            raise ValueError(f"{label} contains non-finite values")
        array = cv2.normalize(finite, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    return np.ascontiguousarray(array)


def sparse_tracks_lk(
    previous: np.ndarray,
    current: np.ndarray,
    params: SparseTrackParams | Mapping[str, Any] | None = None,
) -> FeatureTrackSet2D:
    """Track GFTT points with forward/backward pyramidal LK and explicit rejection."""

    options = _track_params(params)
    before = _gray_u8(previous, "previous")
    after = _gray_u8(current, "current")
    if before.shape != after.shape:
        raise ValueError("previous and current images must have identical geometry")
    height, width = before.shape
    points = cv2.goodFeaturesToTrack(
        before,
        maxCorners=options.max_corners,
        qualityLevel=options.quality_level,
        minDistance=options.min_distance,
        blockSize=options.block_size,
    )
    if points is None or len(points) == 0:
        return FeatureTrackSet2D(
            source_frame_ref=options.source_frame_ref,
            target_frame_ref=options.target_frame_ref,
            source_space=options.source_space,
            target_space=options.target_space,
            source_size=(width, height),
            target_size=(width, height),
            track_ids=(), source_points=(), target_points=(), status=(),
            lk_error=(), fb_error=(), coverage=0.0,
            provenance={"algorithm": "opencv.gftt_pyr_lk_fb", "detected": 0},
            issues=({"code": "insufficient_tracks", "message": "No GFTT features were detected."},),
        )

    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
        options.criteria_iterations,
        options.criteria_epsilon,
    )
    lk_args = {
        "winSize": (options.window_size, options.window_size),
        "maxLevel": options.pyramid_levels,
        "criteria": criteria,
    }
    forward, forward_status, forward_error = cv2.calcOpticalFlowPyrLK(
        before, after, points, None, **lk_args
    )
    if forward is None:
        forward = points.copy()
        forward_status = np.zeros((len(points), 1), dtype=np.uint8)
        forward_error = np.full((len(points), 1), np.inf, dtype=np.float32)
    backward, backward_status, _ = cv2.calcOpticalFlowPyrLK(
        after, before, forward, None, **lk_args
    )
    if backward is None:
        backward = points.copy()
        backward_status = np.zeros((len(points), 1), dtype=np.uint8)

    source = points.reshape(-1, 2).astype(np.float64)
    target = forward.reshape(-1, 2).astype(np.float64)
    returned = backward.reshape(-1, 2).astype(np.float64)
    lk_error = np.asarray(forward_error, dtype=np.float64).reshape(-1)
    fb_error = np.linalg.norm(returned - source, axis=1)
    forward_ok = np.asarray(forward_status).reshape(-1).astype(bool)
    backward_ok = np.asarray(backward_status).reshape(-1).astype(bool)
    finite = np.isfinite(target).all(axis=1) & np.isfinite(returned).all(axis=1)
    in_bounds = (
        (target[:, 0] >= 0) & (target[:, 0] <= width - 1)
        & (target[:, 1] >= 0) & (target[:, 1] <= height - 1)
    )
    valid_lk_error = (
        forward_ok
        & np.isfinite(lk_error)
        & (lk_error >= 0.0)
    )
    valid_fb_error = (
        forward_ok
        & backward_ok
        & finite
        & np.isfinite(fb_error)
        & (fb_error >= 0.0)
    )
    accepted = (
        forward_ok & backward_ok & finite & in_bounds
        & valid_lk_error & (lk_error <= options.max_lk_error)
        & valid_fb_error & (fb_error <= options.max_fb_error)
    )
    safe_target = target.copy()
    safe_target[~np.isfinite(safe_target).all(axis=1)] = source[~np.isfinite(safe_target).all(axis=1)]
    finite_lk = [
        float(value) if valid_lk_error[index] else None
        for index, value in enumerate(lk_error)
    ]
    finite_fb = [
        float(value) if valid_fb_error[index] else None
        for index, value in enumerate(fb_error)
    ]
    coverage = 0.0
    accepted_points = source[accepted]
    if len(accepted_points) >= 3:
        coverage = min(
            1.0,
            float(cv2.contourArea(cv2.convexHull(accepted_points.astype(np.float32))))
            / float(max(1, width * height)),
        )
    return FeatureTrackSet2D(
        source_frame_ref=options.source_frame_ref,
        target_frame_ref=options.target_frame_ref,
        source_space=options.source_space,
        target_space=options.target_space,
        source_size=(width, height),
        target_size=(width, height),
        track_ids=tuple(range(len(source))),
        source_points=tuple(map(tuple, source)),
        target_points=tuple(map(tuple, safe_target)),
        status=tuple("valid" if value else "rejected" for value in accepted),
        lk_error=tuple(finite_lk),
        fb_error=tuple(finite_fb),
        coverage=coverage,
        provenance={
            "algorithm": "opencv.gftt_pyr_lk_fb",
            "detected": len(source),
            "accepted": int(np.count_nonzero(accepted)),
            "params": {
                "max_corners": options.max_corners,
                "quality_level": options.quality_level,
                "min_distance": options.min_distance,
                "block_size": options.block_size,
                "window_size": options.window_size,
                "pyramid_levels": options.pyramid_levels,
                "criteria_iterations": options.criteria_iterations,
                "criteria_epsilon": options.criteria_epsilon,
                "max_lk_error": options.max_lk_error,
                "max_fb_error": options.max_fb_error,
            },
        },
    )


def _invalid_transform(
    tracks: FeatureTrackSet2D,
    code: str,
    message: str,
    *,
    inlier_count: int = 0,
    quality: Mapping[str, Any] | None = None,
) -> FrameTransform2D:
    return FrameTransform2D(
        matrix=np.eye(3, dtype=np.float64),
        model="similarity", direction="source_to_target",
        source_space=tracks.source_space, target_space=tracks.target_space,
        source_frame_ref=tracks.source_frame_ref, target_frame_ref=tracks.target_frame_ref,
        source_size=tracks.source_size, target_size=tracks.target_size,
        valid=False, overlap_ratio=None, inlier_count=inlier_count,
        sample_count=len(tracks.valid_indices()), residual=None,
        quality=dict(quality or {}),
        provenance={"algorithm": "opencv.estimateAffinePartial2D.ransac"},
        issues=({"code": code, "message": message},),
    )


def estimate_global_motion_2d(
    tracks: FeatureTrackSet2D,
    params: GlobalMotionParams | Mapping[str, Any] | None = None,
) -> FrameTransform2D:
    """Estimate a bounded source-to-target similarity transform with RANSAC."""

    options = _motion_params(params)
    indices = np.asarray(tracks.valid_indices(), dtype=np.int32)
    if len(indices) < options.min_tracks:
        return _invalid_transform(
            tracks, "insufficient_tracks",
            f"Only {len(indices)} tracks passed LK filters; {options.min_tracks} required.",
        )
    source = np.asarray(tracks.source_points, dtype=np.float64)[indices]
    target = np.asarray(tracks.target_points, dtype=np.float64)[indices]
    affine, inliers = cv2.estimateAffinePartial2D(
        source,
        target,
        method=cv2.RANSAC,
        ransacReprojThreshold=options.ransac_reproj_threshold,
        maxIters=2000,
        confidence=0.99,
        refineIters=10,
    )
    if affine is None or inliers is None:
        return _invalid_transform(
            tracks, "motion_estimation_failed", "RANSAC could not estimate a similarity transform."
        )
    matrix = np.eye(3, dtype=np.float64)
    matrix[:2] = np.asarray(affine, dtype=np.float64)
    if not np.all(np.isfinite(matrix)) or abs(float(np.linalg.det(matrix))) <= 1e-12:
        return _invalid_transform(
            tracks, "degenerate_transform", "Estimated transform is non-finite or singular."
        )
    inlier_flags = np.asarray(inliers).reshape(-1).astype(bool)
    inlier_count = int(np.count_nonzero(inlier_flags))
    inlier_ratio = inlier_count / float(len(indices))
    quality = {
        "accepted_track_indices": indices.tolist(),
        "inlier_mask": inlier_flags.astype(np.uint8).tolist(),
        "inlier_track_indices": indices[inlier_flags].tolist(),
        "inlier_ratio": inlier_ratio,
    }
    if inlier_count < options.min_inliers or inlier_ratio < options.min_inlier_ratio:
        return _invalid_transform(
            tracks, "insufficient_inliers", "RANSAC inlier support is below configured bounds.",
            inlier_count=inlier_count, quality=quality,
        )
    a, c = float(matrix[0, 0]), float(matrix[1, 0])
    scale = math.hypot(a, c)
    rotation_deg = math.degrees(math.atan2(c, a))
    quality.update({"scale": scale, "rotation_deg": rotation_deg})
    if not options.min_scale <= scale <= options.max_scale:
        return _invalid_transform(
            tracks, "scale_out_of_bounds", "Estimated scale is outside configured bounds.",
            inlier_count=inlier_count, quality=quality,
        )
    if abs(rotation_deg) > options.max_rotation_deg:
        return _invalid_transform(
            tracks, "rotation_out_of_bounds", "Estimated rotation is outside configured bounds.",
            inlier_count=inlier_count, quality=quality,
        )
    projected = cv2.transform(source[inlier_flags, None, :].astype(np.float64), matrix[:2])[:, 0, :]
    residuals = np.linalg.norm(projected - target[inlier_flags], axis=1)
    residual = float(np.median(residuals))
    mask = warp_with_forward_matrix(
        np.full((tracks.source_size[1], tracks.source_size[0]), 255, np.uint8),
        matrix,
        tracks.target_size,
        interpolation=cv2.INTER_NEAREST,
    )
    overlap = float(np.count_nonzero(mask)) / float(mask.size)
    quality["overlap_ratio"] = overlap
    if overlap < options.min_overlap_ratio:
        return _invalid_transform(
            tracks, "motion_low_overlap", "Projected overlap is below configured bound.",
            inlier_count=inlier_count, quality=quality,
        )
    return FrameTransform2D(
        matrix=matrix, model="similarity", direction="source_to_target",
        source_space=tracks.source_space, target_space=tracks.target_space,
        source_frame_ref=tracks.source_frame_ref, target_frame_ref=tracks.target_frame_ref,
        source_size=tracks.source_size, target_size=tracks.target_size,
        valid=True, overlap_ratio=overlap, inlier_count=inlier_count,
        sample_count=len(indices), residual=residual, quality=quality,
        provenance={
            "algorithm": "opencv.estimateAffinePartial2D.ransac",
            "ransac_reproj_threshold": options.ransac_reproj_threshold,
        },
    )


def warp_with_forward_matrix(
    image: np.ndarray,
    matrix: np.ndarray,
    output_size: tuple[int, int],
    *,
    interpolation: int = cv2.INTER_LINEAR,
    border_mode: int = cv2.BORDER_CONSTANT,
    border_value: int | tuple[int, ...] = 0,
) -> np.ndarray:
    width, height = (int(output_size[0]), int(output_size[1]))
    if width <= 0 or height <= 0:
        raise ValueError("output_size must be positive")
    affine = np.asarray(matrix, dtype=np.float64)
    if affine.shape == (3, 3):
        affine = affine[:2]
    if affine.shape != (2, 3) or not np.all(np.isfinite(affine)):
        raise ValueError("forward matrix must be finite 2x3 or 3x3")
    return cv2.warpAffine(
        np.asarray(image), affine, (width, height), flags=interpolation,
        borderMode=border_mode, borderValue=border_value,
    )


def warp_with_forward_transform(
    image: np.ndarray,
    transform: FrameTransform2D,
    output_size: tuple[int, int] | None = None,
    border_mode: str = "constant",
) -> np.ndarray:
    """Warp with a forward source-to-target transform (no caller-visible inverse flag)."""

    if not transform.valid:
        raise ValueError("Cannot warp with an invalid FrameTransform2D")
    if transform.direction != "source_to_target":
        raise ValueError("warp_with_forward_transform requires source_to_target direction")
    modes = {
        "constant": cv2.BORDER_CONSTANT,
        "reflect": cv2.BORDER_REFLECT_101,
        "replicate": cv2.BORDER_REPLICATE,
    }
    if border_mode not in modes:
        raise ValueError(f"Unsupported border mode: {border_mode!r}")
    return warp_with_forward_matrix(
        image,
        transform.normalized_matrix(),
        output_size or transform.target_size,
        border_mode=modes[border_mode],
    )


__all__ = [
    "GlobalMotionParams",
    "SparseTrackParams",
    "estimate_global_motion_2d",
    "sparse_tracks_lk",
    "warp_with_forward_matrix",
    "warp_with_forward_transform",
]
