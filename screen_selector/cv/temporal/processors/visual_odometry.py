"""Calibrated monocular visual odometry with explicit unscaled translation."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
)
from screen_selector.cv.artifacts_2d import FeatureTrackSet2D
from screen_selector.cv.temporal.pose import CameraPoseSE3
from vision.cv_algorithms.sparse_motion import sparse_tracks_lk

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


MONOCULAR_VO_OBSERVATION_SCHEMA = (
    "screph.monocular_visual_odometry_observation.v1"
)
CAMERA_POSE_PLAN_SAMPLE_SCHEMA = (
    "screph.camera_pose_plan_sample.v1"
)

_DEFAULTS: dict[str, Any] = {
    "calibration_width": 0,
    "calibration_height": 0,
    "fx": 0.0,
    "fy": 0.0,
    "cx": 0.0,
    "cy": 0.0,
    "k1": 0.0,
    "k2": 0.0,
    "p1": 0.0,
    "p2": 0.0,
    "k3": 0.0,
    "max_corners": 800,
    "quality_level": 0.01,
    "min_distance": 7.0,
    "block_size": 7,
    "window_size": 21,
    "pyramid_levels": 3,
    "criteria_iterations": 30,
    "criteria_epsilon": 0.01,
    "max_lk_error": 30.0,
    "max_fb_error": 1.0,
    "min_tracks": 24,
    "min_inliers": 16,
    "min_inlier_ratio": 0.5,
    "essential_probability": 0.999,
    "essential_threshold_px": 1.0,
    "min_parallax_degrees": 0.1,
}


def normalize_monocular_visual_odometry_params(
    params: Mapping[str, Any] | None,
) -> dict[str, Any]:
    raw = {
        **_DEFAULTS,
        **{
            key: value
            for key, value in dict(params or {}).items()
            if not str(key).startswith("_")
        },
    }
    profile = None
    if raw.get("camera_profile") is not None:
        from camera_calibration.persistence.codec import profile_from_dict
        from project_core.serialization import thaw_json_value
        # TemporalExecutionContext recursively freezes mappings and sequences.
        # Restore JSON at the profile codec boundary without relaxing its schema.
        profile = profile_from_dict(thaw_json_value(raw["camera_profile"]))
        # Exact optical profile overrides the previous manual coefficient fields.
        # Fisheye is handled explicitly below, never reinterpreted as Brown.
        distortion = profile.D if profile.model == "pinhole_brown5" else (0.,)*5
        raw.update(calibration_width=profile.image_size[0], calibration_height=profile.image_size[1],
            fx=profile.K[0][0], fy=profile.K[1][1], cx=profile.K[0][2], cy=profile.K[1][2],
            **dict(zip(("k1", "k2", "p1", "p2", "k3"), distortion)))
    integer_names = (
        "calibration_width",
        "calibration_height",
        "max_corners",
        "block_size",
        "window_size",
        "pyramid_levels",
        "criteria_iterations",
        "min_tracks",
        "min_inliers",
    )
    float_names = (
        "fx",
        "fy",
        "cx",
        "cy",
        "k1",
        "k2",
        "p1",
        "p2",
        "k3",
        "quality_level",
        "min_distance",
        "criteria_epsilon",
        "max_lk_error",
        "max_fb_error",
        "min_inlier_ratio",
        "essential_probability",
        "essential_threshold_px",
        "min_parallax_degrees",
    )
    normalized = {
        name: int(raw[name])
        for name in integer_names
    }
    normalized.update(
        {
            name: float(raw[name])
            for name in float_names
        }
    )
    if any(
        not math.isfinite(normalized[name])
        for name in float_names
    ):
        raise ValueError("Visual odometry parameters must be finite.")
    if (
        normalized["calibration_width"] <= 0
        or normalized["calibration_height"] <= 0
        or normalized["fx"] <= 0.0
        or normalized["fy"] <= 0.0
    ):
        raise ValueError(
            "Visual odometry requires explicit calibration dimensions and "
            "positive fx/fy."
        )
    if not (
        0.0 <= normalized["cx"] < normalized["calibration_width"]
        and 0.0 <= normalized["cy"] < normalized["calibration_height"]
    ):
        raise ValueError(
            "Visual odometry principal point must lie inside the calibrated "
            "image."
        )
    for name in ("block_size", "window_size"):
        if normalized[name] < 3 or normalized[name] % 2 == 0:
            raise ValueError(f"{name} must be an odd integer >= 3.")
    if (
        normalized["max_corners"] <= 0
        or normalized["criteria_iterations"] <= 0
        or normalized["pyramid_levels"] < 0
    ):
        raise ValueError("Visual odometry feature parameters are invalid.")
    if (
        normalized["min_tracks"] < 8
        or normalized["min_inliers"] < 5
        or normalized["min_inliers"] > normalized["min_tracks"]
    ):
        raise ValueError("Visual odometry track/inlier bounds are invalid.")
    for name in ("quality_level", "min_inlier_ratio"):
        if not 0.0 < normalized[name] <= 1.0:
            raise ValueError(f"{name} must be in (0, 1].")
    if not 0.0 < normalized["essential_probability"] < 1.0:
        raise ValueError("essential_probability must be in (0, 1).")
    for name in (
        "criteria_epsilon",
        "essential_threshold_px",
        "min_parallax_degrees",
    ):
        if normalized[name] <= 0.0:
            raise ValueError(f"{name} must be positive.")
    for name in (
        "min_distance",
        "max_lk_error",
        "max_fb_error",
    ):
        if normalized[name] < 0.0:
            raise ValueError(f"{name} must be non-negative.")
    if profile is not None:
        from camera_calibration.persistence.codec import profile_to_dict
        normalized["camera_profile"] = profile_to_dict(profile)
    if raw.get("calibration_sources") is not None:
        sources = raw["calibration_sources"]
        if not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= 256:
            raise ValueError("Calibration requires 1–256 exact source identities")
        if any(not isinstance(item, Mapping) or set(item) != {"asset_id", "asset_revision_id"}
               or any(not isinstance(item[key], str) or not 0 < len(item[key]) <= 512 for key in item) for item in sources):
            raise ValueError("Invalid calibration source identity")
        if len({(item["asset_id"], item["asset_revision_id"]) for item in sources}) != len(sources):
            raise ValueError("Duplicate calibration source identity")
        normalized["calibration_sources"] = [{key: item[key] for key in ("asset_id", "asset_revision_id")} for item in sources]
    return normalized


def _frame_ref(value: object) -> dict[str, Any]:
    if hasattr(value, "to_dict"):
        return dict(value.to_dict())
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("Visual odometry frame reference is not serializable.")


def monocular_visual_odometry_calibration_ref(
    params: Mapping[str, Any],
) -> str:
    """Return the processor-owned identity of one exact calibration."""

    normalized = normalize_monocular_visual_odometry_params(params)
    if normalized.get("camera_profile") is not None:
        return "camera_profile_sha256:" + normalized["camera_profile"]["digest"]
    payload = {
        name: normalized[name]
        for name in (
            "calibration_width",
            "calibration_height",
            "fx",
            "fy",
            "cx",
            "cy",
            "k1",
            "k2",
            "p1",
            "p2",
            "k3",
        )
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "inline_calibration_sha256:" + hashlib.sha256(encoded).hexdigest()


def _essential_candidates(value: object) -> tuple[np.ndarray, ...]:
    matrix = np.asarray(value, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] != 3:
        return ()
    if matrix.shape == (3, 3):
        return (matrix,)
    if matrix.shape[0] % 3 != 0:
        return ()
    return tuple(
        matrix[index : index + 3]
        for index in range(0, matrix.shape[0], 3)
    )


def _epipolar_residual(
    essential: np.ndarray,
    source: np.ndarray,
    target: np.ndarray,
    intrinsics: np.ndarray,
    mask: np.ndarray,
) -> float | None:
    accepted = np.asarray(mask).reshape(-1).astype(bool)
    if not np.any(accepted):
        return None
    inverse = np.linalg.inv(intrinsics)
    ones = np.ones((len(source), 1), dtype=np.float64)
    source_h = np.concatenate((source, ones), axis=1)
    target_h = np.concatenate((target, ones), axis=1)
    source_n = (inverse @ source_h.T).T
    target_n = (inverse @ target_h.T).T
    errors = np.abs(
        np.einsum(
            "ni,ij,nj->n",
            target_n,
            essential,
            source_n,
        )
    )
    finite = errors[accepted & np.isfinite(errors)]
    return float(np.median(finite)) if finite.size else None


def _median_rotation_compensated_parallax_degrees(
    source: np.ndarray,
    target: np.ndarray,
    intrinsics: np.ndarray,
    rotation: np.ndarray,
    mask: np.ndarray,
) -> float | None:
    accepted = np.asarray(mask).reshape(-1).astype(bool)
    if not np.any(accepted):
        return None
    inverse = np.linalg.inv(intrinsics)
    ones = np.ones((len(source), 1), dtype=np.float64)
    source_rays = (
        inverse @ np.concatenate((source, ones), axis=1).T
    ).T
    target_rays = (
        inverse @ np.concatenate((target, ones), axis=1).T
    ).T
    predicted = (rotation @ source_rays.T).T
    predicted /= np.linalg.norm(predicted, axis=1, keepdims=True)
    target_rays /= np.linalg.norm(
        target_rays,
        axis=1,
        keepdims=True,
    )
    cosine = np.clip(
        np.einsum("ni,ni->n", predicted, target_rays),
        -1.0,
        1.0,
    )
    angles = np.degrees(np.arccos(cosine))
    finite = angles[accepted & np.isfinite(angles)]
    return float(np.median(finite)) if finite.size else None


class CalibratedMonocularVisualOdometryProcessor:
    """Estimate a segment-local camera pose with unit-step translation."""

    processor_id = "uav_calibrated_monocular_visual_odometry_opencv"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE
    normalize_params = staticmethod(
        normalize_monocular_visual_odometry_params
    )

    def __init__(self) -> None:
        self._open = False
        self._params: dict[str, Any] = {}
        self._intrinsics: np.ndarray | None = None
        self._distortion: np.ndarray | None = None
        self._calibration_ref = ""
        self._previous_gray: np.ndarray | None = None
        self._previous_ref: dict[str, Any] | None = None
        self._origin_ref: dict[str, Any] | None = None
        self._origin_from_current = np.eye(4, dtype=np.float64)

    def open(self, context: TemporalExecutionContext) -> None:
        if self._open:
            raise RuntimeError("Visual odometry processor is already open.")
        self._params = normalize_monocular_visual_odometry_params(
            context.params
        )
        if self._params.get("camera_profile") and not self._params.get("calibration_sources"):
            raise ValueError("Exact optical profile requires a frozen recording/source binding")
        self._intrinsics = np.asarray(
            (
                (self._params["fx"], 0.0, self._params["cx"]),
                (0.0, self._params["fy"], self._params["cy"]),
                (0.0, 0.0, 1.0),
            ),
            dtype=np.float64,
        )
        self._distortion = np.asarray(
            (
                self._params["k1"],
                self._params["k2"],
                self._params["p1"],
                self._params["p2"],
                self._params["k3"],
            ),
            dtype=np.float64,
        )
        self._calibration_ref = (
            monocular_visual_odometry_calibration_ref(self._params)
        )
        self._open = True
        self._clear()

    def _clear(self) -> None:
        self._previous_gray = None
        self._previous_ref = None
        self._origin_ref = None
        self._origin_from_current = np.eye(4, dtype=np.float64)

    def _begin_segment(
        self,
        gray: np.ndarray,
        frame_ref: dict[str, Any],
    ) -> None:
        self._previous_gray = gray.copy()
        self._previous_ref = frame_ref
        self._origin_ref = frame_ref
        self._origin_from_current = np.eye(4, dtype=np.float64)

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if not self._open or packet.image is None:
            raise RuntimeError(
                "Visual odometry requires an open calibrated image stream."
            )
        image = np.asarray(packet.image)
        if image.ndim == 3 and image.shape[2] == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        elif image.ndim == 3 and image.shape[2] == 4:
            gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
        elif image.ndim == 2:
            gray = image
        else:
            raise RuntimeError(
                "Visual odometry image geometry is unsupported."
            )
        if gray.dtype != np.uint8:
            finite = np.asarray(gray, dtype=np.float32)
            if not np.all(np.isfinite(finite)):
                raise RuntimeError(
                    "Visual odometry image contains non-finite values."
                )
            gray = cv2.normalize(
                finite,
                None,
                0,
                255,
                cv2.NORM_MINMAX,
            ).astype(np.uint8)
        gray = np.ascontiguousarray(gray)
        expected_size = (
            self._params["calibration_height"],
            self._params["calibration_width"],
        )
        if gray.shape != expected_size:
            raise RuntimeError(
                "Visual odometry frame size does not match the explicit "
                "calibration dimensions."
            )
        current_ref = _frame_ref(packet.source_frame_ref)
        sources = self._params.get("calibration_sources")
        if sources and {key: current_ref.get(key) for key in ("asset_id", "asset_revision_id")} not in sources:
            raise RuntimeError("Visual odometry calibration belongs to another source/revision")
        if self._previous_gray is None:
            self._begin_segment(gray, current_ref)
            pose = self._pose(
                current_ref=current_ref,
                valid=True,
                inlier_count=0,
                sample_count=0,
                residual=None,
                quality={"state": "warmup"},
            )
            return self._observation(
                packet,
                state="warmup",
                pose=pose,
                issue=None,
            )
        assert self._previous_ref is not None
        tracks = sparse_tracks_lk(
            self._previous_gray,
            gray,
            {
                **self._params,
                "source_frame_ref": self._previous_ref,
                "target_frame_ref": current_ref,
            },
        )
        accepted = tracks.valid_indices()
        if len(accepted) < self._params["min_tracks"]:
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="insufficient_tracks",
                message=(
                    "Calibrated visual odometry has too few accepted tracks."
                ),
                sample_count=len(accepted),
            )
        source = np.asarray(
            [tracks.source_points[index] for index in accepted],
            dtype=np.float64,
        )
        target = np.asarray(
            [tracks.target_points[index] for index in accepted],
            dtype=np.float64,
        )
        assert self._intrinsics is not None
        assert self._distortion is not None
        undistort_points = cv2.undistortPoints
        distortion = self._distortion
        embedded_profile = self._params.get("camera_profile")
        if embedded_profile and embedded_profile["model"] == "opencv_fisheye4":
            undistort_points = cv2.fisheye.undistortPoints
            distortion = np.asarray(embedded_profile["D"], dtype=np.float64)
        source_undistorted = undistort_points(
            source.reshape(-1, 1, 2),
            self._intrinsics,
            distortion,
            P=self._intrinsics,
        ).reshape(-1, 2)
        target_undistorted = undistort_points(
            target.reshape(-1, 1, 2),
            self._intrinsics,
            distortion,
            P=self._intrinsics,
        ).reshape(-1, 2)
        try:
            essential, ransac_mask = cv2.findEssentialMat(
                source_undistorted,
                target_undistorted,
                self._intrinsics,
                method=cv2.RANSAC,
                prob=self._params["essential_probability"],
                threshold=self._params["essential_threshold_px"],
            )
        except cv2.error:
            essential, ransac_mask = None, None
        candidates = _essential_candidates(essential)
        if not candidates:
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="essential_matrix_unavailable",
                message="Essential matrix estimation failed.",
                sample_count=len(accepted),
            )
        base_mask = (
            np.ones((len(source_undistorted), 1), dtype=np.uint8)
            if ransac_mask is None
            else np.asarray(ransac_mask, dtype=np.uint8).reshape(-1, 1)
        )
        recovered = []
        for candidate in candidates:
            try:
                count, rotation, translation, pose_mask = cv2.recoverPose(
                    candidate,
                    source_undistorted,
                    target_undistorted,
                    self._intrinsics,
                    mask=base_mask.copy(),
                )
            except cv2.error:
                continue
            recovered.append(
                (
                    int(count),
                    candidate,
                    np.asarray(rotation, dtype=np.float64),
                    np.asarray(translation, dtype=np.float64).reshape(3),
                    np.asarray(pose_mask, dtype=np.uint8).reshape(-1, 1),
                )
            )
        if not recovered:
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="pose_recovery_failed",
                message="Essential pose recovery failed.",
                sample_count=len(accepted),
            )
        (
            inlier_count,
            essential_matrix,
            rotation,
            translation,
            pose_mask,
        ) = max(recovered, key=lambda item: item[0])
        inlier_ratio = inlier_count / float(max(1, len(accepted)))
        if (
            inlier_count < self._params["min_inliers"]
            or inlier_ratio < self._params["min_inlier_ratio"]
        ):
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="insufficient_pose_inliers",
                message=(
                    "Recovered camera pose does not satisfy inlier bounds."
                ),
                sample_count=len(accepted),
                inlier_count=inlier_count,
            )
        translation_norm = float(np.linalg.norm(translation))
        if (
            not math.isfinite(translation_norm)
            or translation_norm <= 1e-12
        ):
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="translation_direction_unavailable",
                message=(
                    "Recovered monocular pose has no finite translation "
                    "direction."
                ),
                sample_count=len(accepted),
                inlier_count=inlier_count,
            )
        translation = translation / translation_norm
        parallax_degrees = (
            _median_rotation_compensated_parallax_degrees(
                source_undistorted,
                target_undistorted,
                self._intrinsics,
                rotation,
                pose_mask,
            )
        )
        if (
            parallax_degrees is None
            or parallax_degrees
            < self._params["min_parallax_degrees"]
        ):
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="insufficient_translation_parallax",
                message=(
                    "Recovered monocular pose has insufficient "
                    "rotation-compensated parallax."
                ),
                sample_count=len(accepted),
                inlier_count=inlier_count,
            )
        relative_current_from_previous = np.eye(4, dtype=np.float64)
        relative_current_from_previous[:3, :3] = rotation
        relative_current_from_previous[:3, 3] = translation
        try:
            previous_from_current = np.linalg.inv(
                relative_current_from_previous
            )
        except np.linalg.LinAlgError:
            return self._invalid_observation(
                packet,
                gray,
                current_ref,
                code="singular_relative_pose",
                message="Recovered relative camera pose is singular.",
                sample_count=len(accepted),
                inlier_count=inlier_count,
            )
        self._origin_from_current = (
            self._origin_from_current @ previous_from_current
        )
        residual = _epipolar_residual(
            essential_matrix,
            source_undistorted,
            target_undistorted,
            self._intrinsics,
            pose_mask,
        )
        pose = self._pose(
            current_ref=current_ref,
            valid=True,
            inlier_count=inlier_count,
            sample_count=len(accepted),
            residual=residual,
            quality={
                "state": "valid",
                "accepted_tracks": len(accepted),
                "inlier_ratio": inlier_ratio,
                "coverage": tracks.coverage,
                "parallax_degrees": parallax_degrees,
            },
        )
        self._previous_gray = gray.copy()
        self._previous_ref = current_ref
        return self._observation(
            packet,
            state="valid",
            pose=pose,
            issue=None,
        )

    def _invalid_observation(
        self,
        packet: DecodedFramePacket,
        gray: np.ndarray,
        current_ref: dict[str, Any],
        *,
        code: str,
        message: str,
        sample_count: int,
        inlier_count: int = 0,
    ) -> TemporalObservation:
        self._begin_segment(gray, current_ref)
        pose = self._pose(
            current_ref=current_ref,
            valid=False,
            inlier_count=inlier_count,
            sample_count=sample_count,
            residual=None,
            quality={"state": "invalid"},
        )
        return self._observation(
            packet,
            state="invalid",
            pose=pose,
            issue={"code": code, "message": message},
        )

    def _pose(
        self,
        *,
        current_ref: dict[str, Any],
        valid: bool,
        inlier_count: int,
        sample_count: int,
        residual: float | None,
        quality: Mapping[str, Any],
    ) -> CameraPoseSE3:
        assert self._origin_ref is not None
        return CameraPoseSE3(
            matrix=tuple(
                tuple(float(value) for value in row)
                for row in self._origin_from_current
            ),
            source_frame_ref=current_ref,
            target_frame_ref=self._origin_ref,
            calibration_ref=self._calibration_ref,
            valid=valid,
            inlier_count=inlier_count,
            sample_count=sample_count,
            residual=residual,
            quality=quality,
        )

    @staticmethod
    def _observation(
        packet: DecodedFramePacket,
        *,
        state: str,
        pose: CameraPoseSE3,
        issue: Mapping[str, Any] | None,
    ) -> TemporalObservation:
        matrix = pose.normalized_matrix()
        payload = {
            "schema_version": MONOCULAR_VO_OBSERVATION_SCHEMA,
            "state": state,
            "camera_pose_sample": {
                "schema_version": CAMERA_POSE_PLAN_SAMPLE_SCHEMA,
                "trajectory_kind": "camera_pose_plan_view",
                "coordinate_space": pose.target_space,
                "units": pose.translation_unit,
                "x": float(matrix[0, 3]),
                "y": float(matrix[2, 3]),
                "valid": bool(pose.valid and state != "invalid"),
                "calibration_ref": pose.calibration_ref,
                "scale_status": pose.scale_status,
            },
            "camera_pose": pose.to_data(),
            "quality": {
                "inliers": pose.inlier_count,
                "samples": pose.sample_count,
                "inlier_ratio": (
                    0.0
                    if pose.sample_count == 0
                    else pose.inlier_count / float(pose.sample_count)
                ),
                "residual": pose.residual,
                "parallax_degrees": pose.quality.get(
                    "parallax_degrees"
                ),
            },
            "issue": None if issue is None else dict(issue),
        }
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            "camera_pose_se3",
            payload,
            empty=state == "invalid",
        )

    def reset(self, reason: str) -> None:
        del reason
        self._clear()

    def close(self, reason: str) -> None:
        del reason
        self._clear()
        self._open = False

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = [
    "CAMERA_POSE_PLAN_SAMPLE_SCHEMA",
    "CalibratedMonocularVisualOdometryProcessor",
    "MONOCULAR_VO_OBSERVATION_SCHEMA",
    "monocular_visual_odometry_calibration_ref",
    "normalize_monocular_visual_odometry_params",
]
