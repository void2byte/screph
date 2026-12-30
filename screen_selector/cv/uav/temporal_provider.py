"""UAV-only temporal provider contribution."""

from __future__ import annotations

import sys

import cv2

from screen_selector.cv.temporal.processors.uav_stabilization import (
    UAV_STABILIZATION_SCHEMA,
    UavSparseStabilizationProcessor,
)
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
    MONOCULAR_VO_OBSERVATION_SCHEMA,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPose3DContract,
    TemporalPresentationKind,
    TemporalTransform2DContract,
    TemporalValueKind,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionCapability
from screen_selector.cv.temporal.provider_capability import (
    TemporalProviderCapabilityContract,
    TemporalResetSemantics,
)

from screen_selector.cv.providers.registry import (
    TemporalProviderDescriptor,
    TemporalProviderParam,
    TemporalProviderRegistry,
)
from screph_process.messages import translate


def register_uav_temporal_providers(registry: TemporalProviderRegistry) -> None:
    """Add temporal providers owned by the UAV CV mode."""
    registry.register(
        TemporalProviderDescriptor(
            provider_id=UavSparseStabilizationProcessor.processor_id,
            display_name="UAV Sparse Camera Stabilization",
            params=(
                TemporalProviderParam("max_corners", translate("CVMessages", "Максимум углов"), "int", 400, 20, 5000, 10),
                TemporalProviderParam("quality_level", translate("CVMessages", "Качество GFTT"), "float", 0.01, 0.0001, 1.0, 0.001),
                TemporalProviderParam("min_distance", translate("CVMessages", "Мин. расстояние"), "float", 7.0, 0.0, 100.0, 0.5),
                TemporalProviderParam("block_size", translate("CVMessages", "Блок GFTT"), "int", 7, 3, 51, 2, "odd_int"),
                TemporalProviderParam("window_size", translate("CVMessages", "Окно LK"), "int", 21, 3, 101, 2, "odd_int"),
                TemporalProviderParam("pyramid_levels", translate("CVMessages", "Уровни LK"), "int", 3, 0, 8, 1),
                TemporalProviderParam("criteria_iterations", translate("CVMessages", "Итерации LK"), "int", 30, 1, 200, 1),
                TemporalProviderParam("criteria_epsilon", "Epsilon LK", "float", 0.01, 0.000001, 1.0, 0.001),
                TemporalProviderParam("max_lk_error", translate("CVMessages", "Макс. ошибка LK"), "float", 30.0, 0.0, 1000.0, 0.5),
                TemporalProviderParam("max_fb_error", translate("CVMessages", "Макс. FB-ошибка"), "float", 1.0, 0.0, 100.0, 0.1),
                TemporalProviderParam("min_tracks", translate("CVMessages", "Мин. треков"), "int", 12, 2, 5000, 1),
                TemporalProviderParam("min_inliers", translate("CVMessages", "Мин. inliers"), "int", 8, 2, 5000, 1),
                TemporalProviderParam("min_inlier_ratio", translate(
                    "CVMessages",
                    "Мин. доля inliers",
                ), "float", 0.5, 0.01, 1.0, 0.01),
                TemporalProviderParam("ransac_reproj_threshold", translate(
                    "CVMessages",
                    "Порог RANSAC",
                ), "float", 2.0, 0.01, 100.0, 0.1),
                TemporalProviderParam("max_rotation_deg", translate("CVMessages", "Макс. поворот"), "float", 12.0, 0.01, 180.0, 0.5),
                TemporalProviderParam("min_scale", translate("CVMessages", "Мин. масштаб"), "float", 0.85, 0.01, 10.0, 0.01),
                TemporalProviderParam("max_scale", translate("CVMessages", "Макс. масштаб"), "float", 1.15, 0.01, 10.0, 0.01),
                TemporalProviderParam("min_overlap_ratio", translate(
                    "CVMessages",
                    "Мин. перекрытие",
                ), "float", 0.7, 0.01, 1.0, 0.01),
                TemporalProviderParam("ema_alpha", "EMA alpha", "float", 0.2, 0.01, 1.0, 0.01),
                TemporalProviderParam("valid_rect_window", translate(
                    "CVMessages",
                    "Окно valid rect",
                ), "int", 30, 1, 1000, 1),
                TemporalProviderParam("emit_track_points", translate(
                    "CVMessages",
                    "Сохранять точки треков",
                ), "bool", False),
                TemporalProviderParam("max_debug_tracks", translate(
                    "CVMessages",
                    "Диагностические треки",
                ), "int", 64, 0, 1000, 1),
            ),
            algorithm_id="opencv.gftt_pyr_lk_affine_partial_ransac",
            implementation_id="screph.uav_sparse_stabilization",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            supports_live=True,
            target="cpu",
            presentation_support="trajectory",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_supported=True,
            capability=TemporalProviderCapabilityContract(
                method_id="stabilize_camera_motion",
                graph_outputs=(("temporal_stabilizer", ("uav_stabilization_transform",)),),
                execution_capability=(
                    TemporalExecutionCapability.STATEFUL_SEQUENCE
                ),
                reset_semantics=TemporalResetSemantics.RESET_STATE,
                supported_gap_policies=("reset", "fail", "explicit_gap"),
                supported_directions=("forward", "backward"),
                supported_scopes=(
                    "offline_range",
                    "offline_clip",
                    "offline_timeline",
                    "window_preview",
                    "live",
                ),
                output_schemas=(
                TemporalOutputSchema(
                    output_kind="uav_stabilization_transform",
                    schema_version=UAV_STABILIZATION_SCHEMA,
                    alignment=TemporalOutputAlignment.FRAME,
                    presentation_kinds=(
                        TemporalPresentationKind.TABLE,
                        TemporalPresentationKind.TRAJECTORY,
                    ),
                    preferred_presentation=(
                        TemporalPresentationKind.TRAJECTORY
                    ),
                    coordinate_space="frame_px",
                    clock_domain="timeline_frame",
                    fields=(
                        TemporalOutputField(
                            "image_trajectory_sample.x",
                            "Image path X",
                            TemporalValueKind.FLOAT,
                            unit="px",
                            role="trajectory_x",
                        ),
                        TemporalOutputField(
                            "image_trajectory_sample.y",
                            "Image path Y",
                            TemporalValueKind.FLOAT,
                            unit="px",
                            role="trajectory_y",
                        ),
                        TemporalOutputField(
                            "image_trajectory_sample.valid",
                            "Valid",
                            TemporalValueKind.BOOLEAN,
                            role="trajectory_valid",
                        ),
                        TemporalOutputField(
                            "image_trajectory_sample.coordinate_space",
                            "Coordinate space",
                            TemporalValueKind.TEXT,
                            role="trajectory_coordinate_space",
                        ),
                        TemporalOutputField(
                            "image_trajectory_sample.units",
                            "Units",
                            TemporalValueKind.TEXT,
                            role="trajectory_units",
                        ),
                        TemporalOutputField(
                            "image_trajectory_sample.trajectory_kind",
                            "Trajectory kind",
                            TemporalValueKind.TEXT,
                            role="trajectory_kind",
                        ),
                        TemporalOutputField(
                            "state",
                            "State",
                            TemporalValueKind.TEXT,
                            role="state",
                            required=False,
                        ),
                        TemporalOutputField(
                            "quality.inlier_ratio",
                            "Inlier ratio",
                            TemporalValueKind.FLOAT,
                            unit="ratio",
                            role="quality",
                            required=False,
                        ),
                    ),
                    trajectory_kind="image_2d",
                    transform_2d=TemporalTransform2DContract(
                        path="raw_path_transform",
                        transform_kind="image_2d",
                        model="similarity",
                        direction="source_to_target",
                        source_space="frame_px",
                        target_space="frame_px",
                        translation_unit="px",
                        rotation_unit="rad",
                        frame_convention=(
                            "origin_frame_to_current_frame"
                        ),
                    ),
                ),
                ),
            ),
        ),
        UavSparseStabilizationProcessor,
    )
    registry.register(
        TemporalProviderDescriptor(
            provider_id=(
                CalibratedMonocularVisualOdometryProcessor.processor_id
            ),
            display_name="Calibrated Monocular Visual Odometry",
            params=(
                TemporalProviderParam(
                    "calibration_width",
                    "Calibration width",
                    "int",
                    0,
                    0,
                    32768,
                    1,
                ),
                TemporalProviderParam(
                    "calibration_height",
                    "Calibration height",
                    "int",
                    0,
                    0,
                    32768,
                    1,
                ),
                TemporalProviderParam(
                    "fx", "Focal length X", "float", 0.0, 0.0, 100000.0, 0.1
                ),
                TemporalProviderParam(
                    "fy", "Focal length Y", "float", 0.0, 0.0, 100000.0, 0.1
                ),
                TemporalProviderParam(
                    "cx", "Principal point X", "float", 0.0, 0.0, 32768.0, 0.1
                ),
                TemporalProviderParam(
                    "cy", "Principal point Y", "float", 0.0, 0.0, 32768.0, 0.1
                ),
                TemporalProviderParam("k1", "Distortion k1", "float", 0.0, -10.0, 10.0, 0.0001),
                TemporalProviderParam("k2", "Distortion k2", "float", 0.0, -10.0, 10.0, 0.0001),
                TemporalProviderParam("p1", "Distortion p1", "float", 0.0, -10.0, 10.0, 0.0001),
                TemporalProviderParam("p2", "Distortion p2", "float", 0.0, -10.0, 10.0, 0.0001),
                TemporalProviderParam("k3", "Distortion k3", "float", 0.0, -10.0, 10.0, 0.0001),
                TemporalProviderParam("max_corners", "Maximum corners", "int", 800, 8, 10000, 1),
                TemporalProviderParam("quality_level", "GFTT quality", "float", 0.01, 0.0001, 1.0, 0.001),
                TemporalProviderParam("min_distance", "Minimum distance", "float", 7.0, 0.0, 1000.0, 0.5),
                TemporalProviderParam("block_size", "GFTT block", "int", 7, 3, 51, 2, "odd_int"),
                TemporalProviderParam("window_size", "LK window", "int", 21, 3, 101, 2, "odd_int"),
                TemporalProviderParam("pyramid_levels", "LK pyramid levels", "int", 3, 0, 8, 1),
                TemporalProviderParam("criteria_iterations", "LK iterations", "int", 30, 1, 500, 1),
                TemporalProviderParam("criteria_epsilon", "LK epsilon", "float", 0.01, 0.000001, 1.0, 0.001),
                TemporalProviderParam("max_lk_error", "Maximum LK error", "float", 30.0, 0.0, 10000.0, 0.5),
                TemporalProviderParam("max_fb_error", "Maximum FB error", "float", 1.0, 0.0, 1000.0, 0.1),
                TemporalProviderParam("min_tracks", "Minimum tracks", "int", 24, 8, 10000, 1),
                TemporalProviderParam("min_inliers", "Minimum pose inliers", "int", 16, 5, 10000, 1),
                TemporalProviderParam("min_inlier_ratio", "Minimum inlier ratio", "float", 0.5, 0.01, 1.0, 0.01),
                TemporalProviderParam("essential_probability", "Essential RANSAC probability", "float", 0.999, 0.5, 0.999999, 0.0001),
                TemporalProviderParam("essential_threshold_px", "Essential RANSAC threshold", "float", 1.0, 0.0001, 100.0, 0.1),
                TemporalProviderParam("min_parallax_degrees", "Minimum translation parallax", "float", 0.1, 0.0001, 45.0, 0.01),
            ),
            algorithm_id="opencv.gftt_lk_essential_recover_pose",
            implementation_id="screph.calibrated_monocular_vo",
            implementation_version="1",
            dependency_versions={
                "opencv": cv2.__version__,
                "python": sys.version.split()[0],
            },
            supports_live=True,
            target="cpu",
            presentation_support="trajectory",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_issue_codes=(
                "sequence_camera_calibration_required",
            ),
            capability=TemporalProviderCapabilityContract(
                method_id="estimate_visual_odometry",
                execution_capability=(
                    TemporalExecutionCapability.STATEFUL_SEQUENCE
                ),
                reset_semantics=TemporalResetSemantics.RESET_STATE,
                supported_gap_policies=("reset", "fail", "explicit_gap"),
                supported_directions=("forward", "backward"),
                supported_scopes=(
                    "offline_range",
                    "offline_clip",
                    "offline_timeline",
                    "window_preview",
                    "live",
                ),
                output_schemas=(
                TemporalOutputSchema(
                    output_kind="camera_pose_se3",
                    schema_version=MONOCULAR_VO_OBSERVATION_SCHEMA,
                    alignment=TemporalOutputAlignment.FRAME,
                    presentation_kinds=(
                        TemporalPresentationKind.TABLE,
                        TemporalPresentationKind.TRAJECTORY,
                    ),
                    preferred_presentation=(
                        TemporalPresentationKind.TRAJECTORY
                    ),
                    coordinate_space="vo_origin_frame",
                    clock_domain="timeline_frame",
                    fields=(
                        TemporalOutputField(
                            "camera_pose_sample.x",
                            "Pose plan X",
                            TemporalValueKind.FLOAT,
                            unit="unit_step",
                            role="trajectory_x",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.y",
                            "Pose plan Z",
                            TemporalValueKind.FLOAT,
                            unit="unit_step",
                            role="trajectory_y",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.valid",
                            "Valid",
                            TemporalValueKind.BOOLEAN,
                            role="trajectory_valid",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.coordinate_space",
                            "Coordinate space",
                            TemporalValueKind.TEXT,
                            role="trajectory_coordinate_space",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.units",
                            "Units",
                            TemporalValueKind.TEXT,
                            role="trajectory_units",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.trajectory_kind",
                            "Trajectory kind",
                            TemporalValueKind.TEXT,
                            role="trajectory_kind",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.calibration_ref",
                            "Calibration",
                            TemporalValueKind.TEXT,
                            role="calibration_ref",
                        ),
                        TemporalOutputField(
                            "camera_pose_sample.scale_status",
                            "Scale status",
                            TemporalValueKind.TEXT,
                            role="scale_status",
                        ),
                        TemporalOutputField(
                            "state",
                            "State",
                            TemporalValueKind.TEXT,
                            role="state",
                            required=False,
                        ),
                        TemporalOutputField(
                            "quality.inlier_ratio",
                            "Inlier ratio",
                            TemporalValueKind.FLOAT,
                            unit="ratio",
                            role="quality",
                            required=False,
                        ),
                        TemporalOutputField(
                            "quality.parallax_degrees",
                            "Rotation-compensated parallax",
                            TemporalValueKind.FLOAT,
                            unit="deg",
                            role="quality",
                            required=False,
                        ),
                    ),
                    trajectory_kind="camera_pose_plan_view",
                    calibration_required=True,
                    pose_3d=TemporalPose3DContract(
                        path="camera_pose",
                        pose_kind="camera_pose_se3",
                        direction=(
                            "current_camera_to_origin_camera"
                        ),
                        source_space="camera_frame",
                        target_space="vo_origin_frame",
                        translation_unit="unit_step",
                        rotation_unit="rad",
                        scale_status="unit_step_unscaled",
                        frame_convention=(
                            "current_camera_to_segment_origin_camera"
                        ),
                        trajectory_x_axis="x",
                        trajectory_y_axis="z",
                    ),
                ),
                ),
            ),
        ),
        CalibratedMonocularVisualOdometryProcessor,
    )


__all__ = ["register_uav_temporal_providers"]
