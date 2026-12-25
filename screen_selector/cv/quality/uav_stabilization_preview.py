"""Plan 40A metric policy for the UAV stabilization preview output."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.supported_surface import (
    CVSurfaceComponentKind,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryManifest,
    build_surface_inventory_manifest,
    collect_temporal_provider_registrations,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
)

from .benchmark import CVQualityMetricMeasurement
from .coverage import (
    CVQualityCapabilityMetricPolicy,
    CVQualityCoverageStatus,
    CVQualityCoverageTable,
    build_quality_coverage_table,
)
from .farneback_preview import MOTION_STABILIZATION_METRIC_FAMILY_REF
from .registry import (
    CVQualityMetricDefinition,
    CVQualityMetricDirection,
    CVQualityMetricRegistry,
    CVQualityThresholdProfile,
)


UAV_STABILIZATION_PROVIDER_REF = "uav_sparse_stabilization_opencv"
UAV_STABILIZATION_OUTPUT_KIND = "uav_stabilization_transform"
UAV_STABILIZATION_OUTPUT_SCHEMA_VERSION = (
    "screph.uav_stabilization_observation.v1"
)
UAV_STABILIZATION_SURFACE_POLICY_REF = (
    "policy.cv.surface.uav.video_file.stabilization_preview.windows_source.v1"
)
UAV_STABILIZATION_INVENTORY_REVISION = (
    "inventory.cv.surface.uav.video_file.stabilization_preview.v1"
)
UAV_STABILIZATION_QUALITY_POLICY_REF = (
    "policy.cv.quality.uav.video_file.stabilization_preview."
    "corner_reprojection.v1"
)
UAV_STABILIZATION_QUALITY_POLICY_REVISION = (
    "quality_policy.uav.video_file.stabilization_preview.v1"
)

MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF = (
    "metric.registration.mean_corner_reprojection_error.frame_corners.v1"
)
MEAN_CORNER_REPROJECTION_ERROR_FORMULA_REVISION = (
    "formula.registration.mean_euclidean_error.four_frame_corners.v1"
)
MEAN_CORNER_REPROJECTION_ERROR_UNIT = "px"
MEAN_CORNER_REPROJECTION_ERROR_PRIMITIVE_SUCCESS_REF = (
    "success.registration.mean_corner_reprojection_error.frame_corners.v1"
)
UAV_STABILIZATION_PREVIEW_WORKFLOW_SUCCESS_REF = (
    "success.sequence.uav_stabilization_transform.schema_valid.v1"
)

_EXPECTED_TRANSFORM_BINDING = {
    "path": "raw_path_transform",
    "transform_kind": "image_2d",
    "model": "similarity",
    "direction": "source_to_target",
    "source_space": "frame_px",
    "target_space": "frame_px",
    "translation_unit": "px",
    "rotation_unit": "rad",
    "frame_convention": "origin_frame_to_current_frame",
}


@dataclass(frozen=True, slots=True)
class UavStabilizationPreviewQualityVertical:
    surface_manifest: CVSurfaceInventoryManifest
    metric_registry: CVQualityMetricRegistry
    coverage_table: CVQualityCoverageTable
    surface_policy: CVSurfaceIdentityPolicy
    metric_policy: CVQualityCapabilityMetricPolicy

    def __post_init__(self) -> None:
        if len(self.surface_manifest.entries) != 1:
            raise ValueError(
                "UAV stabilization quality vertical requires one surface."
            )
        if len(self.coverage_table.entries) != 1:
            raise ValueError(
                "UAV stabilization quality vertical requires one coverage row."
            )
        if (
            self.coverage_table.entries[0].status
            is not CVQualityCoverageStatus.AVAILABLE
        ):
            raise ValueError(
                "UAV stabilization metric coverage must be available."
            )
        definition = self.metric_registry.metric(
            MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
        )
        profiles = self.metric_registry.threshold_profiles
        if definition is None:
            raise ValueError(
                "UAV stabilization metric definition is unavailable."
            )
        if not profiles and definition.threshold_profile_ref:
            raise ValueError(
                "UAV stabilization metric threshold identity is incomplete."
            )
        if profiles:
            if len(profiles) != 1:
                raise ValueError(
                    "UAV stabilization accepts one explicit threshold profile."
                )
            profile = profiles[0]
            if (
                definition.threshold_profile_ref != profile.threshold_ref
                or profile.metric_ref
                != MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
                or profile.unit != MEAN_CORNER_REPROJECTION_ERROR_UNIT
                or profile.direction
                is not CVQualityMetricDirection.LOWER_IS_BETTER
            ):
                raise ValueError(
                    "UAV stabilization threshold contract is incompatible."
                )

    @property
    def capability_key(self) -> str:
        return self.surface_manifest.entries[0].capability_key


def mean_corner_reprojection_error_metric_definition(
    *,
    threshold_profile_ref: str = "",
) -> CVQualityMetricDefinition:
    return CVQualityMetricDefinition(
        metric_ref=MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
        unit=MEAN_CORNER_REPROJECTION_ERROR_UNIT,
        threshold_profile_ref=threshold_profile_ref,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        definition_revision=(
            MEAN_CORNER_REPROJECTION_ERROR_FORMULA_REVISION
        ),
    )


def measure_mean_corner_reprojection_error(
    predicted_transform: FrameTransform2D,
    ground_truth_transform: FrameTransform2D,
    *,
    dataset_revision_ref: str,
    dataset_slice_ref: str,
) -> CVQualityMetricMeasurement:
    """Measure mean Euclidean error at the four source-frame corners."""

    if not isinstance(predicted_transform, FrameTransform2D):
        raise TypeError("predicted_transform must be a FrameTransform2D.")
    if not isinstance(ground_truth_transform, FrameTransform2D):
        raise TypeError("ground_truth_transform must be a FrameTransform2D.")
    if not predicted_transform.valid or not ground_truth_transform.valid:
        raise ValueError("corner reprojection error requires valid transforms.")
    predicted_identity = (
        predicted_transform.direction,
        predicted_transform.source_space,
        predicted_transform.target_space,
        predicted_transform.source_frame_ref,
        predicted_transform.target_frame_ref,
        predicted_transform.source_size,
        predicted_transform.target_size,
    )
    ground_truth_identity = (
        ground_truth_transform.direction,
        ground_truth_transform.source_space,
        ground_truth_transform.target_space,
        ground_truth_transform.source_frame_ref,
        ground_truth_transform.target_frame_ref,
        ground_truth_transform.source_size,
        ground_truth_transform.target_size,
    )
    if predicted_identity != ground_truth_identity:
        raise ValueError(
            "predicted and ground-truth transform identities must match."
        )
    if predicted_identity[:3] != (
        "source_to_target",
        "frame_px",
        "frame_px",
    ):
        raise ValueError(
            "corner reprojection error requires source_to_target frame_px."
        )
    width, height = predicted_transform.source_size
    if width < 2 or height < 2:
        raise ValueError(
            "corner reprojection error requires a two-dimensional frame."
        )
    corners = (
        (0.0, 0.0),
        (float(width - 1), 0.0),
        (float(width - 1), float(height - 1)),
        (0.0, float(height - 1)),
    )
    predicted = np.asarray(
        predicted_transform.map_points(corners),
        dtype=np.float64,
    )
    ground_truth = np.asarray(
        ground_truth_transform.map_points(corners),
        dtype=np.float64,
    )
    distances = np.linalg.norm(predicted - ground_truth, axis=1)
    value = float(np.mean(distances, dtype=np.float64))
    if not math.isfinite(value):
        raise ValueError("corner reprojection error is not finite.")
    return CVQualityMetricMeasurement(
        metric_ref=MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
        dataset_revision_ref=dataset_revision_ref,
        dataset_slice_ref=dataset_slice_ref,
        value=value,
        unit=MEAN_CORNER_REPROJECTION_ERROR_UNIT,
        sample_count=len(corners),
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
    schema = resolver(
        UAV_STABILIZATION_PROVIDER_REF,
        UAV_STABILIZATION_OUTPUT_KIND,
    )
    if schema is None:
        raise ValueError(
            "UAV stabilization output schema is not registered."
        )
    transform = schema.transform_2d
    if (
        schema.schema_version
        != UAV_STABILIZATION_OUTPUT_SCHEMA_VERSION
        or schema.alignment is not TemporalOutputAlignment.FRAME
        or schema.coordinate_space != "frame_px"
        or schema.clock_domain != "timeline_frame"
        or transform is None
        or transform.to_dict() != _EXPECTED_TRANSFORM_BINDING
    ):
        raise ValueError(
            "UAV stabilization output schema does not match the metric policy."
        )


def build_uav_stabilization_preview_quality_vertical(
    temporal_provider_registry: Any,
    *,
    threshold_profile: CVQualityThresholdProfile | None = None,
) -> UavStabilizationPreviewQualityVertical:
    if threshold_profile is not None and not isinstance(
        threshold_profile,
        CVQualityThresholdProfile,
    ):
        raise TypeError(
            "threshold_profile must be a typed owner-supplied profile."
        )
    if threshold_profile is not None and (
        threshold_profile.metric_ref
        != MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
        or threshold_profile.unit != MEAN_CORNER_REPROJECTION_ERROR_UNIT
        or threshold_profile.direction
        is not CVQualityMetricDirection.LOWER_IS_BETTER
    ):
        raise ValueError(
            "threshold_profile does not match corner reprojection contract."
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
        and item.component_id == UAV_STABILIZATION_PROVIDER_REF
        and item.output_kind == UAV_STABILIZATION_OUTPUT_KIND
    )
    if len(matches) != 1:
        raise ValueError(
            "expected one exact registered UAV stabilization output."
        )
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
        policy_ref=UAV_STABILIZATION_SURFACE_POLICY_REF,
    )
    surface_manifest = build_surface_inventory_manifest(
        (registration,),
        (surface_policy,),
        inventory_revision=UAV_STABILIZATION_INVENTORY_REVISION,
    )
    metric_policy = CVQualityCapabilityMetricPolicy(
        capability_key=surface_manifest.entries[0].capability_key,
        metric_family_ref=MOTION_STABILIZATION_METRIC_FAMILY_REF,
        metric_refs=(MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,),
        primitive_success_ref=(
            MEAN_CORNER_REPROJECTION_ERROR_PRIMITIVE_SUCCESS_REF
        ),
        workflow_success_ref=(
            UAV_STABILIZATION_PREVIEW_WORKFLOW_SUCCESS_REF
        ),
        policy_ref=UAV_STABILIZATION_QUALITY_POLICY_REF,
    )
    metric_registry = CVQualityMetricRegistry(
        metric_definitions=(
            mean_corner_reprojection_error_metric_definition(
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
        policy_revision=UAV_STABILIZATION_QUALITY_POLICY_REVISION,
    )
    return UavStabilizationPreviewQualityVertical(
        surface_manifest=surface_manifest,
        metric_registry=metric_registry,
        coverage_table=coverage_table,
        surface_policy=surface_policy,
        metric_policy=metric_policy,
    )


__all__ = [
    "MEAN_CORNER_REPROJECTION_ERROR_FORMULA_REVISION",
    "MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF",
    "MEAN_CORNER_REPROJECTION_ERROR_PRIMITIVE_SUCCESS_REF",
    "MEAN_CORNER_REPROJECTION_ERROR_UNIT",
    "UAV_STABILIZATION_INVENTORY_REVISION",
    "UAV_STABILIZATION_OUTPUT_KIND",
    "UAV_STABILIZATION_OUTPUT_SCHEMA_VERSION",
    "UAV_STABILIZATION_PREVIEW_WORKFLOW_SUCCESS_REF",
    "UAV_STABILIZATION_PROVIDER_REF",
    "UAV_STABILIZATION_QUALITY_POLICY_REF",
    "UAV_STABILIZATION_QUALITY_POLICY_REVISION",
    "UAV_STABILIZATION_SURFACE_POLICY_REF",
    "UavStabilizationPreviewQualityVertical",
    "build_uav_stabilization_preview_quality_vertical",
    "mean_corner_reprojection_error_metric_definition",
    "measure_mean_corner_reprojection_error",
]
