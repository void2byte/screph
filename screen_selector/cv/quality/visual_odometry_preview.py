"""Plan 40A metric policy for calibrated monocular visual odometry."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from screen_selector.cv.supported_surface import (
    CVSurfaceComponentKind,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryManifest,
    build_surface_inventory_manifest,
    collect_temporal_provider_registrations,
)
from screen_selector.cv.temporal.output_schema import TemporalOutputAlignment
from screen_selector.cv.temporal.pose import CameraPoseSE3

from .benchmark import CVQualityMetricMeasurement
from .coverage import (
    CVQualityCapabilityMetricPolicy,
    CVQualityCoverageStatus,
    CVQualityCoverageTable,
    build_quality_coverage_table,
)
from .registry import (
    CVQualityMetricDefinition,
    CVQualityMetricDirection,
    CVQualityMetricRegistry,
    CVQualityThresholdProfile,
)


MONOCULAR_VO_PROVIDER_REF = (
    "uav_calibrated_monocular_visual_odometry_opencv"
)
MONOCULAR_VO_OUTPUT_KIND = "camera_pose_se3"
MONOCULAR_VO_OUTPUT_SCHEMA_VERSION = (
    "screph.monocular_visual_odometry_observation.v1"
)
MONOCULAR_VO_SURFACE_POLICY_REF = (
    "policy.cv.surface.uav.video_file.monocular_vo_preview."
    "windows_source.v1"
)
MONOCULAR_VO_INVENTORY_REVISION = (
    "inventory.cv.surface.uav.video_file.monocular_vo_preview.v1"
)
MONOCULAR_VO_QUALITY_POLICY_REF = (
    "policy.cv.quality.uav.video_file.monocular_vo_preview."
    "rotation_geodesic_error.v1"
)
MONOCULAR_VO_QUALITY_POLICY_REVISION = (
    "quality_policy.uav.video_file.monocular_vo_preview.v1"
)
POSE_ESTIMATION_METRIC_FAMILY_REF = "metric_family.pose_estimation.v1"
MONOCULAR_VO_ROTATION_ERROR_METRIC_REF = (
    "metric.pose.rotation_geodesic_error."
    "current_camera_to_segment_origin.v1"
)
MONOCULAR_VO_ROTATION_ERROR_FORMULA_REVISION = (
    "formula.pose.so3_geodesic_angle.current_camera_to_segment_origin.v1"
)
MONOCULAR_VO_ROTATION_ERROR_UNIT = "rad"
MONOCULAR_VO_ROTATION_ERROR_PRIMITIVE_SUCCESS_REF = (
    "success.pose.rotation_geodesic_error."
    "current_camera_to_segment_origin.v1"
)
MONOCULAR_VO_PREVIEW_WORKFLOW_SUCCESS_REF = (
    "success.sequence.monocular_vo.camera_pose_se3.schema_valid.v1"
)

_EXPECTED_POSE_3D_BINDING = {
    "path": "camera_pose",
    "pose_kind": "camera_pose_se3",
    "direction": "current_camera_to_origin_camera",
    "source_space": "camera_frame",
    "target_space": "vo_origin_frame",
    "translation_unit": "unit_step",
    "rotation_unit": "rad",
    "scale_status": "unit_step_unscaled",
    "frame_convention": "current_camera_to_segment_origin_camera",
    "trajectory_x_axis": "x",
    "trajectory_y_axis": "z",
}


@dataclass(frozen=True, slots=True)
class MonocularVoPreviewQualityVertical:
    surface_manifest: CVSurfaceInventoryManifest
    metric_registry: CVQualityMetricRegistry
    coverage_table: CVQualityCoverageTable
    surface_policy: CVSurfaceIdentityPolicy
    metric_policy: CVQualityCapabilityMetricPolicy

    def __post_init__(self) -> None:
        if len(self.surface_manifest.entries) != 1:
            raise ValueError("monocular VO quality vertical requires one surface.")
        if len(self.coverage_table.entries) != 1:
            raise ValueError(
                "monocular VO quality vertical requires one coverage row."
            )
        if (
            self.coverage_table.entries[0].status
            is not CVQualityCoverageStatus.AVAILABLE
        ):
            raise ValueError("monocular VO metric coverage must be available.")
        definition = self.metric_registry.metric(
            MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
        )
        profiles = self.metric_registry.threshold_profiles
        if definition is None:
            raise ValueError(
                "monocular VO metric definition is unavailable."
            )
        if not profiles and definition.threshold_profile_ref:
            raise ValueError(
                "monocular VO metric threshold identity is incomplete."
            )
        if profiles:
            if len(profiles) != 1:
                raise ValueError(
                    "monocular VO accepts one explicit threshold profile."
                )
            profile = profiles[0]
            if (
                definition.threshold_profile_ref != profile.threshold_ref
                or profile.metric_ref
                != MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
                or profile.unit != MONOCULAR_VO_ROTATION_ERROR_UNIT
                or profile.direction
                is not CVQualityMetricDirection.LOWER_IS_BETTER
            ):
                raise ValueError(
                    "monocular VO threshold contract is incompatible."
                )

    @property
    def capability_key(self) -> str:
        return self.surface_manifest.entries[0].capability_key


def monocular_vo_rotation_error_metric_definition(
    *,
    threshold_profile_ref: str = "",
) -> CVQualityMetricDefinition:
    return CVQualityMetricDefinition(
        metric_ref=MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
        unit=MONOCULAR_VO_ROTATION_ERROR_UNIT,
        threshold_profile_ref=threshold_profile_ref,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        definition_revision=(
            MONOCULAR_VO_ROTATION_ERROR_FORMULA_REVISION
        ),
    )


def measure_camera_pose_rotation_geodesic_error(
    predicted_pose: CameraPoseSE3,
    ground_truth_pose: CameraPoseSE3,
    *,
    dataset_revision_ref: str,
    dataset_slice_ref: str,
) -> CVQualityMetricMeasurement:
    """Measure the scale-independent geodesic angle between two SO(3) poses."""

    if not isinstance(predicted_pose, CameraPoseSE3):
        raise TypeError("predicted_pose must be a CameraPoseSE3.")
    if not isinstance(ground_truth_pose, CameraPoseSE3):
        raise TypeError("ground_truth_pose must be a CameraPoseSE3.")
    if not predicted_pose.valid or not ground_truth_pose.valid:
        raise ValueError("rotation error requires valid camera poses.")
    identity_fields = (
        "schema_version",
        "pose_kind",
        "direction",
        "source_space",
        "target_space",
        "source_frame_ref",
        "target_frame_ref",
        "translation_unit",
        "rotation_unit",
        "scale_status",
        "frame_convention",
        "calibration_ref",
    )
    predicted_identity = tuple(
        getattr(predicted_pose, name) for name in identity_fields
    )
    ground_truth_identity = tuple(
        getattr(ground_truth_pose, name) for name in identity_fields
    )
    if predicted_identity != ground_truth_identity:
        raise ValueError(
            "predicted and ground-truth camera pose identities must match."
        )
    expected_identity = (
        "screph.camera_pose_se3.v1",
        "camera_pose_se3",
        "current_camera_to_origin_camera",
        "camera_frame",
        "vo_origin_frame",
    )
    if predicted_identity[:5] != expected_identity or (
        predicted_pose.rotation_unit != MONOCULAR_VO_ROTATION_ERROR_UNIT
        or predicted_pose.scale_status != "unit_step_unscaled"
    ):
        raise ValueError(
            "rotation error requires the exact unscaled monocular VO pose."
        )
    predicted_rotation = predicted_pose.normalized_matrix()[:3, :3]
    ground_truth_rotation = ground_truth_pose.normalized_matrix()[:3, :3]
    relative_rotation = predicted_rotation @ ground_truth_rotation.T
    cosine = float((np.trace(relative_rotation) - 1.0) * 0.5)
    value = math.acos(max(-1.0, min(1.0, cosine)))
    if not math.isfinite(value):
        raise ValueError("camera pose rotation error is not finite.")
    return CVQualityMetricMeasurement(
        metric_ref=MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
        dataset_revision_ref=dataset_revision_ref,
        dataset_slice_ref=dataset_slice_ref,
        value=value,
        unit=MONOCULAR_VO_ROTATION_ERROR_UNIT,
        sample_count=1,
    )


def _validate_exact_output_schema(temporal_provider_registry: object) -> None:
    resolver = getattr(
        temporal_provider_registry,
        "resolve_output_schema",
        None,
    )
    if not callable(resolver):
        raise TypeError(
            "temporal provider registry must resolve output schemas."
        )
    schema = resolver(MONOCULAR_VO_PROVIDER_REF, MONOCULAR_VO_OUTPUT_KIND)
    if schema is None:
        raise ValueError("monocular VO output schema is not registered.")
    pose = schema.pose_3d
    if (
        schema.schema_version != MONOCULAR_VO_OUTPUT_SCHEMA_VERSION
        or schema.alignment is not TemporalOutputAlignment.FRAME
        or schema.coordinate_space != "vo_origin_frame"
        or schema.clock_domain != "timeline_frame"
        or schema.trajectory_kind != "camera_pose_plan_view"
        or not schema.calibration_required
        or pose is None
        or pose.to_dict() != _EXPECTED_POSE_3D_BINDING
    ):
        raise ValueError(
            "monocular VO output schema does not match the metric policy."
        )


def build_monocular_vo_preview_quality_vertical(
    temporal_provider_registry: Any,
    *,
    threshold_profile: CVQualityThresholdProfile | None = None,
) -> MonocularVoPreviewQualityVertical:
    if threshold_profile is not None and not isinstance(
        threshold_profile,
        CVQualityThresholdProfile,
    ):
        raise TypeError(
            "threshold_profile must be a typed owner-supplied profile."
        )
    if threshold_profile is not None and (
        threshold_profile.metric_ref
        != MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
        or threshold_profile.unit != MONOCULAR_VO_ROTATION_ERROR_UNIT
        or threshold_profile.direction
        is not CVQualityMetricDirection.LOWER_IS_BETTER
    ):
        raise ValueError(
            "threshold_profile does not match monocular VO rotation contract."
        )
    _validate_exact_output_schema(temporal_provider_registry)
    registrations = collect_temporal_provider_registrations(
        temporal_provider_registry,
        app_modes=("uav",),
    )
    matches = tuple(
        item
        for item in registrations
        if item.component_kind is CVSurfaceComponentKind.TEMPORAL_PROVIDER
        and item.component_id == MONOCULAR_VO_PROVIDER_REF
        and item.output_kind == MONOCULAR_VO_OUTPUT_KIND
    )
    if len(matches) != 1:
        raise ValueError("expected one exact registered monocular VO output.")
    registration = matches[0]
    surface_policy = CVSurfaceIdentityPolicy(
        component_kind=registration.component_kind,
        component_id=registration.component_id,
        app_mode=registration.app_mode,
        output_kind=registration.output_kind,
        execution_role="sequence_workspace.temporal_stateful",
        source_kind="video_file",
        backend_profile="opencv.builtin.cpu",
        output_intent="preview",
        platform_profile="windows.desktop",
        build_profile="source",
        policy_ref=MONOCULAR_VO_SURFACE_POLICY_REF,
    )
    surface_manifest = build_surface_inventory_manifest(
        (registration,),
        (surface_policy,),
        inventory_revision=MONOCULAR_VO_INVENTORY_REVISION,
    )
    metric_policy = CVQualityCapabilityMetricPolicy(
        capability_key=surface_manifest.entries[0].capability_key,
        metric_family_ref=POSE_ESTIMATION_METRIC_FAMILY_REF,
        metric_refs=(MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,),
        primitive_success_ref=(
            MONOCULAR_VO_ROTATION_ERROR_PRIMITIVE_SUCCESS_REF
        ),
        workflow_success_ref=MONOCULAR_VO_PREVIEW_WORKFLOW_SUCCESS_REF,
        policy_ref=MONOCULAR_VO_QUALITY_POLICY_REF,
    )
    metric_registry = CVQualityMetricRegistry(
        metric_definitions=(
            monocular_vo_rotation_error_metric_definition(
                threshold_profile_ref=(
                    threshold_profile.threshold_ref
                    if threshold_profile is not None
                    else ""
                ),
            ),
        ),
        threshold_profiles=(
            (threshold_profile,) if threshold_profile is not None else ()
        ),
    )
    coverage_table = build_quality_coverage_table(
        surface_manifest,
        (metric_policy,),
        metric_registry,
        policy_revision=MONOCULAR_VO_QUALITY_POLICY_REVISION,
    )
    return MonocularVoPreviewQualityVertical(
        surface_manifest=surface_manifest,
        metric_registry=metric_registry,
        coverage_table=coverage_table,
        surface_policy=surface_policy,
        metric_policy=metric_policy,
    )


__all__ = [
    "MONOCULAR_VO_INVENTORY_REVISION",
    "MONOCULAR_VO_OUTPUT_KIND",
    "MONOCULAR_VO_OUTPUT_SCHEMA_VERSION",
    "MONOCULAR_VO_PREVIEW_WORKFLOW_SUCCESS_REF",
    "MONOCULAR_VO_PROVIDER_REF",
    "MONOCULAR_VO_QUALITY_POLICY_REF",
    "MONOCULAR_VO_QUALITY_POLICY_REVISION",
    "MONOCULAR_VO_ROTATION_ERROR_FORMULA_REVISION",
    "MONOCULAR_VO_ROTATION_ERROR_METRIC_REF",
    "MONOCULAR_VO_ROTATION_ERROR_PRIMITIVE_SUCCESS_REF",
    "MONOCULAR_VO_ROTATION_ERROR_UNIT",
    "MONOCULAR_VO_SURFACE_POLICY_REF",
    "MonocularVoPreviewQualityVertical",
    "POSE_ESTIMATION_METRIC_FAMILY_REF",
    "build_monocular_vo_preview_quality_vertical",
    "measure_camera_pose_rotation_geodesic_error",
    "monocular_vo_rotation_error_metric_definition",
]
