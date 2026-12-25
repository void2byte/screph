"""Stateful UAV camera-motion stabilization over shared sparse-motion kernels."""

from __future__ import annotations

from collections import deque
import math
from typing import Any, Mapping

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.cv.artifacts_2d import FeatureTrackSet2D, FrameTransform2D
from vision.cv_algorithms.sparse_motion import (
    estimate_global_motion_2d,
    sparse_tracks_lk,
    warp_with_forward_matrix,
)

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


UAV_STABILIZATION_SCHEMA = "screph.uav_stabilization_observation.v1"
IMAGE_TRAJECTORY_SAMPLE_SCHEMA = (
    "screph.image_transform_trajectory_sample_2d.v1"
)

_DEFAULTS: dict[str, Any] = {
    "max_corners": 400,
    "quality_level": 0.01,
    "min_distance": 7.0,
    "block_size": 7,
    "window_size": 21,
    "pyramid_levels": 3,
    "criteria_iterations": 30,
    "criteria_epsilon": 0.01,
    "max_lk_error": 30.0,
    "max_fb_error": 1.0,
    "min_tracks": 12,
    "min_inliers": 8,
    "min_inlier_ratio": 0.5,
    "ransac_reproj_threshold": 2.0,
    "max_rotation_deg": 12.0,
    "min_scale": 0.85,
    "max_scale": 1.15,
    "min_overlap_ratio": 0.7,
    "ema_alpha": 0.2,
    "valid_rect_window": 30,
    "emit_track_points": False,
    "max_debug_tracks": 64,
}


def normalize_uav_stabilization_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = {**_DEFAULTS, **dict(params or {})}
    normalized = {
        "max_corners": int(raw["max_corners"]),
        "quality_level": float(raw["quality_level"]),
        "min_distance": float(raw["min_distance"]),
        "block_size": int(raw["block_size"]),
        "window_size": int(raw["window_size"]),
        "pyramid_levels": int(raw["pyramid_levels"]),
        "criteria_iterations": int(raw["criteria_iterations"]),
        "criteria_epsilon": float(raw["criteria_epsilon"]),
        "max_lk_error": float(raw["max_lk_error"]),
        "max_fb_error": float(raw["max_fb_error"]),
        "min_tracks": int(raw["min_tracks"]),
        "min_inliers": int(raw["min_inliers"]),
        "min_inlier_ratio": float(raw["min_inlier_ratio"]),
        "ransac_reproj_threshold": float(raw["ransac_reproj_threshold"]),
        "max_rotation_deg": float(raw["max_rotation_deg"]),
        "min_scale": float(raw["min_scale"]),
        "max_scale": float(raw["max_scale"]),
        "min_overlap_ratio": float(raw["min_overlap_ratio"]),
        "ema_alpha": float(raw["ema_alpha"]),
        "valid_rect_window": int(raw["valid_rect_window"]),
        "emit_track_points": bool(raw["emit_track_points"]),
        "max_debug_tracks": int(raw["max_debug_tracks"]),
    }
    for name in ("block_size", "window_size"):
        if normalized[name] < 3 or normalized[name] % 2 == 0:
            raise ValueError(f"{name} must be an odd integer >= 3")
    if normalized["max_corners"] <= 0 or normalized["criteria_iterations"] <= 0:
        raise ValueError("feature and criteria counts must be positive")
    if normalized["pyramid_levels"] < 0 or normalized["valid_rect_window"] <= 0:
        raise ValueError("pyramid_levels/valid_rect_window are invalid")
    if normalized["max_debug_tracks"] < 0:
        raise ValueError("max_debug_tracks must be non-negative")
    if not 0 < normalized["quality_level"] <= 1:
        raise ValueError("quality_level must be in (0, 1]")
    if not 0 < normalized["min_inlier_ratio"] <= 1:
        raise ValueError("min_inlier_ratio must be in (0, 1]")
    if not 0 < normalized["min_overlap_ratio"] <= 1:
        raise ValueError("min_overlap_ratio must be in (0, 1]")
    if not 0 < normalized["ema_alpha"] <= 1:
        raise ValueError("ema_alpha must be in (0, 1]")
    if not 0 < normalized["min_scale"] <= normalized["max_scale"]:
        raise ValueError("scale bounds are invalid")
    for name in (
        "min_distance", "criteria_epsilon", "max_lk_error", "max_fb_error",
        "ransac_reproj_threshold", "max_rotation_deg",
    ):
        if normalized[name] < 0 or (name in {"criteria_epsilon", "ransac_reproj_threshold", "max_rotation_deg"} and normalized[name] == 0):
            raise ValueError(f"{name} is invalid")
    if normalized["min_tracks"] < 2 or normalized["min_inliers"] < 2:
        raise ValueError("min_tracks/min_inliers must be >= 2")
    return normalized


def _frame_ref(value) -> dict[str, Any]:
    return value.to_dict() if hasattr(value, "to_dict") else dict(value)


def _identity_transform(
    frame_ref: Mapping[str, Any],
    size: tuple[int, int],
    *,
    target_ref: Mapping[str, Any] | None = None,
    target_space: str = "frame_px",
) -> FrameTransform2D:
    return FrameTransform2D(
        matrix=np.eye(3), model="similarity", direction="source_to_target",
        source_space="frame_px", target_space=target_space,
        source_frame_ref=frame_ref, target_frame_ref=target_ref or frame_ref,
        source_size=size, target_size=size, valid=True, overlap_ratio=1.0,
        provenance={"operation": "warmup_identity"},
    )


def _stabilized_ref(frame_ref: Mapping[str, Any]) -> dict[str, Any]:
    return {"kind": "stabilized_frame", "source_frame_ref": dict(frame_ref)}


def _similarity_components(matrix: np.ndarray) -> np.ndarray:
    scale = max(1e-12, math.hypot(float(matrix[0, 0]), float(matrix[1, 0])))
    return np.asarray(
        (
            float(matrix[0, 2]),
            float(matrix[1, 2]),
            math.atan2(float(matrix[1, 0]), float(matrix[0, 0])),
            math.log(scale),
        ),
        dtype=np.float64,
    )


def _similarity_matrix(components: np.ndarray) -> np.ndarray:
    tx, ty, angle, log_scale = (float(value) for value in components)
    scale = math.exp(log_scale)
    cosine, sine = math.cos(angle) * scale, math.sin(angle) * scale
    return np.asarray(
        ((cosine, -sine, tx), (sine, cosine, ty), (0.0, 0.0, 1.0)),
        dtype=np.float64,
    )


def _forward_inverse(transform: FrameTransform2D) -> FrameTransform2D:
    return FrameTransform2D(
        matrix=np.linalg.inv(transform.normalized_matrix()),
        model=transform.model,
        direction="source_to_target",
        source_space=transform.target_space,
        target_space=transform.source_space,
        source_frame_ref=transform.target_frame_ref,
        target_frame_ref=transform.source_frame_ref,
        source_size=transform.target_size,
        target_size=transform.source_size,
        valid=True,
        overlap_ratio=transform.overlap_ratio,
        provenance={
            "operation": "forward_inverse",
            "source_frame_ref": transform.source_frame_ref,
            "target_frame_ref": transform.target_frame_ref,
        },
    )


def _largest_true_rectangle(mask: np.ndarray) -> dict[str, int] | None:
    binary = np.asarray(mask, dtype=bool)
    if binary.ndim != 2 or not np.any(binary):
        return None
    heights = np.zeros(binary.shape[1], dtype=np.int32)
    best = (0, 0, 0, 0, 0)  # area, x, y, width, height
    for y, row in enumerate(binary):
        heights = np.where(row, heights + 1, 0)
        stack: list[int] = []
        for x in range(binary.shape[1] + 1):
            current = int(heights[x]) if x < binary.shape[1] else 0
            while stack and int(heights[stack[-1]]) > current:
                top = stack.pop()
                height = int(heights[top])
                left = stack[-1] + 1 if stack else 0
                width = x - left
                area = width * height
                if area > best[0]:
                    best = (area, left, y - height + 1, width, height)
            stack.append(x)
    if best[0] <= 0:
        return None
    return {"x": best[1], "y": best[2], "width": best[3], "height": best[4]}


def _compact_tracks(
    tracks: FeatureTrackSet2D,
    transform: FrameTransform2D,
    limit: int,
) -> dict[str, Any]:
    accepted = set(tracks.valid_indices())
    inliers = {int(value) for value in transform.quality.get("inlier_track_indices", ())}
    ordered = sorted(range(len(tracks.track_ids)), key=lambda index: (index not in inliers, index not in accepted, index))
    sample = []
    for index in ordered[:limit]:
        sample.append(
            {
                "track_id": tracks.track_ids[index],
                "source": list(tracks.source_points[index]),
                "target": list(tracks.target_points[index]),
                "lk_accepted": index in accepted,
                "ransac_inlier": index in inliers,
                "lk_error": None if tracks.lk_error is None else tracks.lk_error[index],
                "fb_error": None if tracks.fb_error is None else tracks.fb_error[index],
            }
        )
    return {
        "schema_version": "screph.feature_tracks_summary.v1",
        "detected": len(tracks.track_ids),
        "accepted": len(accepted),
        "inliers": len(inliers),
        "coverage": tracks.coverage,
        "sample": sample,
        "sample_truncated": len(sample) < len(tracks.track_ids),
    }


class UavSparseStabilizationProcessor:
    processor_id = "uav_sparse_stabilization_opencv"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE
    presentation_support = "none"
    normalize_params = staticmethod(normalize_uav_stabilization_params)

    def __init__(self) -> None:
        self._open = False
        self._params: dict[str, Any] = {}
        self._previous_gray: np.ndarray | None = None
        self._previous_ref: dict[str, Any] | None = None
        self._origin_ref: dict[str, Any] | None = None
        self._raw_path: FrameTransform2D | None = None
        self._smoothed_components: np.ndarray | None = None
        self._valid_masks: deque[np.ndarray] = deque()

    def open(self, context: TemporalExecutionContext) -> None:
        if self._open:
            raise RuntimeError("UAV stabilization processor is already open")
        supplied = {key: value for key, value in dict(context.params).items() if not key.startswith("_")}
        self._params = normalize_uav_stabilization_params(supplied)
        self._params["_processing_scale"] = float(context.params.get("_processing_scale", 1.0))
        self._open = True
        self._clear_sequence()

    def _clear_sequence(self) -> None:
        self._previous_gray = None
        self._previous_ref = None
        self._origin_ref = None
        self._raw_path = None
        self._smoothed_components = None
        self._valid_masks = deque(maxlen=max(1, int(self._params.get("valid_rect_window", 30))))

    def _begin_segment(self, gray: np.ndarray, frame_ref: dict[str, Any]) -> tuple[FrameTransform2D, FrameTransform2D, FrameTransform2D]:
        size = (gray.shape[1], gray.shape[0])
        self._previous_gray = gray.copy()
        self._previous_ref = frame_ref
        self._origin_ref = frame_ref
        self._raw_path = _identity_transform(frame_ref, size)
        self._smoothed_components = np.zeros(4, dtype=np.float64)
        stable_ref = _stabilized_ref(frame_ref)
        smoothed = _identity_transform(frame_ref, size, target_ref=stable_ref, target_space="stabilized_frame_px")
        correction = _identity_transform(frame_ref, size, target_ref=stable_ref, target_space="stabilized_frame_px")
        self._valid_masks.clear()
        self._valid_masks.append(np.ones((size[1], size[0]), dtype=bool))
        return self._raw_path, smoothed, correction

    def process(self, packet: DecodedFramePacket) -> TemporalObservation | tuple[TemporalObservation, ...]:
        if not self._open or packet.image is None:
            raise RuntimeError("UAV stabilization requires an open image packet")
        image = np.asarray(packet.image)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        if gray.dtype != np.uint8:
            gray = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        gray = np.ascontiguousarray(gray)
        current_ref = _frame_ref(packet.source_frame_ref)
        size = (gray.shape[1], gray.shape[0])
        if self._previous_gray is None:
            raw, smoothed, correction = self._begin_segment(gray, current_ref)
            return self._observation(
                packet, state="warmup", interframe=None, raw=raw,
                smoothed=smoothed, correction=correction, tracks=None,
                valid_rect={"x": 0, "y": 0, "width": size[0], "height": size[1]},
                issue=None,
            )
        if self._previous_gray.shape != gray.shape:
            raw, smoothed, _correction = self._begin_segment(gray, current_ref)
            return self._observation(
                packet, state="invalid", interframe=None, raw=raw,
                smoothed=smoothed, correction=None, tracks=None, valid_rect=None,
                issue={
                    "code": "frame_geometry_changed",
                    "message": "Frame geometry changed inside one stabilization sequence.",
                    "details": {"segment_reset": True},
                },
            )
        assert self._previous_ref is not None and self._raw_path is not None
        tracks = sparse_tracks_lk(
            self._previous_gray,
            gray,
            {**self._params, "source_frame_ref": self._previous_ref, "target_frame_ref": current_ref},
        )
        interframe = estimate_global_motion_2d(tracks, self._params)
        if not interframe.valid:
            code = str(interframe.issues[0].get("code") if interframe.issues else "invalid_motion")
            message = str(interframe.issues[0].get("message") if interframe.issues else "Motion estimate is invalid.")
            raw, smoothed, _correction = self._begin_segment(gray, current_ref)
            return self._observation(
                packet, state="invalid", interframe=interframe, raw=raw,
                smoothed=smoothed, correction=None, tracks=tracks, valid_rect=None,
                issue={"code": code, "message": message, "details": {"segment_reset": True}},
            )

        composed_path = self._raw_path.then(interframe)
        raw = FrameTransform2D(
            matrix=composed_path.matrix,
            model="similarity", direction="source_to_target",
            source_space="frame_px", target_space="frame_px",
            source_frame_ref=self._origin_ref, target_frame_ref=current_ref,
            source_size=size, target_size=size, valid=True,
            provenance={
                "operation": "accumulated_interframe_path",
                "sequence_number": packet.sequence_number,
            },
        )
        raw_components = _similarity_components(raw.normalized_matrix())
        assert self._smoothed_components is not None
        alpha = float(self._params["ema_alpha"])
        delta_angle = math.atan2(
            math.sin(raw_components[2] - self._smoothed_components[2]),
            math.cos(raw_components[2] - self._smoothed_components[2]),
        )
        target_components = raw_components.copy()
        target_components[2] = self._smoothed_components[2] + delta_angle
        self._smoothed_components = (
            alpha * target_components + (1.0 - alpha) * self._smoothed_components
        )
        stable_ref = _stabilized_ref(current_ref)
        smoothed = FrameTransform2D(
            matrix=_similarity_matrix(self._smoothed_components),
            model="similarity", direction="source_to_target",
            source_space="frame_px", target_space="stabilized_frame_px",
            source_frame_ref=self._origin_ref, target_frame_ref=stable_ref,
            source_size=size, target_size=size, valid=True,
            provenance={"operation": "causal_ema_path", "ema_alpha": alpha},
        )
        correction_composed = _forward_inverse(raw).then(smoothed)
        valid_mask = warp_with_forward_matrix(
            np.full((size[1], size[0]), 255, np.uint8),
            correction_composed.normalized_matrix(),
            size,
            interpolation=cv2.INTER_NEAREST,
        ) > 0
        overlap = float(np.count_nonzero(valid_mask)) / float(valid_mask.size)
        correction = FrameTransform2D(
            matrix=correction_composed.matrix,
            model="similarity", direction="source_to_target",
            source_space="frame_px", target_space="stabilized_frame_px",
            source_frame_ref=current_ref, target_frame_ref=stable_ref,
            source_size=size, target_size=size, valid=True, overlap_ratio=overlap,
            provenance={"operation": "smoothed_path_then_inverse_raw_path"},
        )
        self._valid_masks.append(valid_mask)
        window_overlap = np.logical_and.reduce(tuple(self._valid_masks))
        valid_rect = _largest_true_rectangle(window_overlap)
        self._previous_gray = gray.copy()
        self._previous_ref = current_ref
        self._raw_path = raw
        return self._observation(
            packet, state="valid", interframe=interframe, raw=raw,
            smoothed=smoothed, correction=correction, tracks=tracks,
            valid_rect=valid_rect, issue=None,
        )

    def _observation(
        self,
        packet: DecodedFramePacket,
        *,
        state: str,
        interframe: FrameTransform2D | None,
        raw: FrameTransform2D,
        smoothed: FrameTransform2D,
        correction: FrameTransform2D | None,
        tracks: FeatureTrackSet2D | None,
        valid_rect: Mapping[str, int] | None,
        issue: Mapping[str, Any] | None,
    ) -> TemporalObservation | tuple[TemporalObservation, ...]:
        valid_indices = () if tracks is None else tracks.valid_indices()
        inliers = 0 if interframe is None else interframe.inlier_count
        fb_values = () if tracks is None or tracks.fb_error is None else tuple(
            value for index, value in enumerate(tracks.fb_error)
            if index in valid_indices and value is not None
        )
        quality = {
            "detected": 0 if tracks is None else len(tracks.track_ids),
            "tracked": 0 if tracks is None else sum(value is not None for value in (tracks.lk_error or ())),
            "accepted": len(valid_indices),
            "inliers": inliers,
            "inlier_ratio": (
                0.0 if interframe is None or interframe.sample_count == 0
                else inliers / float(interframe.sample_count)
            ),
            "median_fb_error": float(np.median(fb_values)) if fb_values else None,
            "residual": None if interframe is None else interframe.residual,
            "overlap": None if correction is None else correction.overlap_ratio,
        }
        raw_matrix = raw.normalized_matrix()
        payload = {
            "schema_version": UAV_STABILIZATION_SCHEMA,
            "state": state,
            "image_trajectory_sample": {
                "schema_version": IMAGE_TRAJECTORY_SAMPLE_SCHEMA,
                "trajectory_kind": "image_2d",
                "coordinate_space": raw.target_space,
                "units": "px",
                "frame_convention": "origin_frame_to_current_frame",
                "x": float(raw_matrix[0, 2]),
                "y": float(raw_matrix[1, 2]),
                "valid": bool(state != "invalid" and raw.valid),
            },
            "interframe_transform": None if interframe is None else interframe.to_data(),
            "raw_path_transform": raw.to_data(),
            "smoothed_path_transform": smoothed.to_data(),
            "correction_transform": None if correction is None else correction.to_data(),
            "tracks": (
                {"schema_version": "screph.feature_tracks_summary.v1", "detected": 0, "accepted": 0, "inliers": 0, "sample": [], "sample_truncated": False}
                if tracks is None
                else _compact_tracks(tracks, interframe or raw, int(self._params["max_debug_tracks"]))
            ),
            "quality": quality,
            "valid_rect": None if valid_rect is None else dict(valid_rect),
            "processing_scale": float(self._params.get("_processing_scale", 1.0)),
            "issue": None if issue is None else dict(issue),
        }
        main = TemporalObservation(
            packet.sequence_number, packet.source_frame_ref,
            "uav_stabilization_transform", payload,
            empty=state == "invalid",
        )
        if not self._params["emit_track_points"] or tracks is None:
            return main
        track_payload = tracks.to_data()
        track_payload["ransac_inlier_track_indices"] = list(
            (interframe or raw).quality.get("inlier_track_indices", ())
        )
        return (
            main,
            TemporalObservation(
                packet.sequence_number, packet.source_frame_ref,
                "feature_tracks_2d", track_payload,
                empty=not bool(tracks.valid_indices()),
            ),
        )

    def reset(self, reason: str) -> None:
        del reason
        if self._open:
            self._clear_sequence()

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def close(self, reason: str) -> None:
        del reason
        self._clear_sequence()
        self._open = False


__all__ = [
    "IMAGE_TRAJECTORY_SAMPLE_SCHEMA",
    "UAV_STABILIZATION_SCHEMA",
    "UavSparseStabilizationProcessor",
    "normalize_uav_stabilization_params",
]
