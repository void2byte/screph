"""Owner-approved Plan 39/40 policy for one Farneback preview surface."""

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


GENERAL_VIDEO_FILE_FARNEBACK_PROVIDER_REF = (
    "screph.opencv.optical_flow_farneback.v1"
)
GENERAL_VIDEO_FILE_FARNEBACK_OUTPUT_KIND = "optical_flow_metric"
GENERAL_VIDEO_FILE_FARNEBACK_SURFACE_POLICY_REF = (
    "policy.cv.surface.general.video_file.farneback_preview.windows_source.v1"
)
GENERAL_VIDEO_FILE_FARNEBACK_INVENTORY_REVISION = (
    "inventory.cv.surface.general.video_file.farneback_preview.v1"
)
GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REF = (
    "policy.cv.quality.general.video_file.farneback_preview.aee.v1"
)
GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REVISION = (
    "quality_policy.general.video_file.farneback_preview.v1"
)

AVERAGE_ENDPOINT_ERROR_METRIC_REF = (
    "metric.motion.average_endpoint_error.valid_pixels.v1"
)
AVERAGE_ENDPOINT_ERROR_FORMULA_REVISION = (
    "formula.motion.average_endpoint_error.euclidean_valid_pixels.v1"
)
AVERAGE_ENDPOINT_ERROR_UNIT = "px/frame"
MOTION_STABILIZATION_METRIC_FAMILY_REF = (
    "metric_family.motion_stabilization.v1"
)
AVERAGE_ENDPOINT_ERROR_PRIMITIVE_SUCCESS_REF = (
    "success.motion.average_endpoint_error.valid_pixels.v1"
)
FARNEBACK_PAIR_PREVIEW_WORKFLOW_SUCCESS_REF = (
    "success.sequence.farneback_pair_preview.schema_valid.v1"
)


@dataclass(frozen=True, slots=True)
class GeneralVideoFileFarnebackPreviewQualityVertical:
    surface_manifest: CVSurfaceInventoryManifest
    metric_registry: CVQualityMetricRegistry
    coverage_table: CVQualityCoverageTable
    surface_policy: CVSurfaceIdentityPolicy
    metric_policy: CVQualityCapabilityMetricPolicy

    def __post_init__(self) -> None:
        if len(self.surface_manifest.entries) != 1:
            raise ValueError("Farneback preview vertical requires one surface.")
        if len(self.coverage_table.entries) != 1:
            raise ValueError("Farneback preview vertical requires one coverage row.")
        entry = self.coverage_table.entries[0]
        if entry.status is not CVQualityCoverageStatus.AVAILABLE:
            raise ValueError(
                "Farneback preview metric coverage must be available."
            )
        definition = self.metric_registry.metric(
            AVERAGE_ENDPOINT_ERROR_METRIC_REF
        )
        profiles = self.metric_registry.threshold_profiles
        if definition is None:
            raise ValueError(
                "Farneback preview metric definition is unavailable."
            )
        if not profiles and definition.threshold_profile_ref:
            raise ValueError(
                "Farneback preview metric threshold identity is incomplete."
            )
        if profiles:
            if len(profiles) != 1:
                raise ValueError(
                    "Farneback preview accepts one explicit threshold profile."
                )
            profile = profiles[0]
            if (
                definition.threshold_profile_ref != profile.threshold_ref
                or profile.metric_ref != AVERAGE_ENDPOINT_ERROR_METRIC_REF
                or profile.unit != AVERAGE_ENDPOINT_ERROR_UNIT
                or profile.direction is not CVQualityMetricDirection.LOWER_IS_BETTER
            ):
                raise ValueError(
                    "Farneback preview threshold contract is incompatible."
                )

    @property
    def capability_key(self) -> str:
        return self.surface_manifest.entries[0].capability_key


def average_endpoint_error_metric_definition(
    *,
    threshold_profile_ref: str = "",
) -> CVQualityMetricDefinition:
    return CVQualityMetricDefinition(
        metric_ref=AVERAGE_ENDPOINT_ERROR_METRIC_REF,
        unit=AVERAGE_ENDPOINT_ERROR_UNIT,
        threshold_profile_ref=threshold_profile_ref,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        definition_revision=AVERAGE_ENDPOINT_ERROR_FORMULA_REVISION,
    )


def measure_average_endpoint_error(
    predicted_flow: object,
    ground_truth_flow: object,
    *,
    valid_mask: object | None,
    dataset_revision_ref: str,
    dataset_slice_ref: str,
) -> CVQualityMetricMeasurement:
    """Compute mean Euclidean flow error over an explicit valid-pixel set."""

    predicted = np.asarray(predicted_flow)
    ground_truth = np.asarray(ground_truth_flow)
    if predicted.shape != ground_truth.shape:
        raise ValueError(
            "predicted and ground-truth flow shapes must match exactly."
        )
    if predicted.ndim != 3 or predicted.shape[-1] != 2:
        raise ValueError("flow arrays must have shape (height, width, 2).")
    if predicted.shape[0] < 1 or predicted.shape[1] < 1:
        raise ValueError("flow arrays must contain at least one pixel.")
    if not np.issubdtype(predicted.dtype, np.number) or not np.issubdtype(
        ground_truth.dtype,
        np.number,
    ):
        raise TypeError("flow arrays must contain numeric values.")
    if valid_mask is None:
        mask = np.ones(predicted.shape[:2], dtype=np.bool_)
    else:
        mask = np.asarray(valid_mask)
        if mask.dtype != np.bool_:
            raise TypeError("valid_mask must contain boolean values.")
        if mask.shape != predicted.shape[:2]:
            raise ValueError(
                "valid_mask shape must match the flow spatial dimensions."
            )
    sample_count = int(np.count_nonzero(mask))
    if sample_count < 1:
        raise ValueError("average endpoint error needs valid pixels.")
    predicted_valid = np.asarray(predicted[mask], dtype=np.float64)
    ground_truth_valid = np.asarray(ground_truth[mask], dtype=np.float64)
    if not np.all(np.isfinite(predicted_valid)):
        raise ValueError("predicted flow contains non-finite valid pixels.")
    if not np.all(np.isfinite(ground_truth_valid)):
        raise ValueError("ground-truth flow contains non-finite valid pixels.")
    distances = np.linalg.norm(
        predicted_valid - ground_truth_valid,
        axis=1,
    )
    value = float(np.mean(distances, dtype=np.float64))
    if not math.isfinite(value):
        raise ValueError("average endpoint error is not finite.")
    return CVQualityMetricMeasurement(
        metric_ref=AVERAGE_ENDPOINT_ERROR_METRIC_REF,
        dataset_revision_ref=dataset_revision_ref,
        dataset_slice_ref=dataset_slice_ref,
        value=value,
        unit=AVERAGE_ENDPOINT_ERROR_UNIT,
        sample_count=sample_count,
    )


def build_general_video_file_farneback_preview_quality_vertical(
    temporal_provider_registry: Any,
    *,
    threshold_profile: CVQualityThresholdProfile | None = None,
) -> GeneralVideoFileFarnebackPreviewQualityVertical:
    if threshold_profile is not None and not isinstance(
        threshold_profile,
        CVQualityThresholdProfile,
    ):
        raise TypeError(
            "threshold_profile must be a typed owner-supplied profile."
        )
    if threshold_profile is not None and (
        threshold_profile.metric_ref != AVERAGE_ENDPOINT_ERROR_METRIC_REF
        or threshold_profile.unit != AVERAGE_ENDPOINT_ERROR_UNIT
        or threshold_profile.direction
        is not CVQualityMetricDirection.LOWER_IS_BETTER
    ):
        raise ValueError(
            "threshold_profile does not match Farneback AEE contract."
        )
    registrations = collect_temporal_provider_registrations(
        temporal_provider_registry,
        app_modes=("general",),
    )
    matches = tuple(
        item
        for item in registrations
        if item.component_kind is CVSurfaceComponentKind.TEMPORAL_PROVIDER
        and item.component_id == GENERAL_VIDEO_FILE_FARNEBACK_PROVIDER_REF
        and item.output_kind == GENERAL_VIDEO_FILE_FARNEBACK_OUTPUT_KIND
    )
    if len(matches) != 1:
        raise ValueError(
            "expected one exact registered Farneback optical-flow output."
        )
    registration = matches[0]
    surface_policy = CVSurfaceIdentityPolicy(
        component_kind=registration.component_kind,
        component_id=registration.component_id,
        app_mode=registration.app_mode,
        output_kind=registration.output_kind,
        execution_role="sequence_workspace.temporal_pair",
        source_kind="video_file",
        backend_profile="opencv.builtin.cpu",
        output_intent="preview",
        platform_profile="windows.desktop",
        build_profile="source",
        policy_ref=GENERAL_VIDEO_FILE_FARNEBACK_SURFACE_POLICY_REF,
    )
    surface_manifest = build_surface_inventory_manifest(
        (registration,),
        (surface_policy,),
        inventory_revision=(
            GENERAL_VIDEO_FILE_FARNEBACK_INVENTORY_REVISION
        ),
    )
    capability_key = surface_manifest.entries[0].capability_key
    metric_policy = CVQualityCapabilityMetricPolicy(
        capability_key=capability_key,
        metric_family_ref=MOTION_STABILIZATION_METRIC_FAMILY_REF,
        metric_refs=(AVERAGE_ENDPOINT_ERROR_METRIC_REF,),
        primitive_success_ref=(
            AVERAGE_ENDPOINT_ERROR_PRIMITIVE_SUCCESS_REF
        ),
        workflow_success_ref=(
            FARNEBACK_PAIR_PREVIEW_WORKFLOW_SUCCESS_REF
        ),
        policy_ref=GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REF,
    )
    metric_registry = CVQualityMetricRegistry(
        metric_definitions=(
            average_endpoint_error_metric_definition(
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
        policy_revision=(
            GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REVISION
        ),
    )
    return GeneralVideoFileFarnebackPreviewQualityVertical(
        surface_manifest=surface_manifest,
        metric_registry=metric_registry,
        coverage_table=coverage_table,
        surface_policy=surface_policy,
        metric_policy=metric_policy,
    )


__all__ = [
    "AVERAGE_ENDPOINT_ERROR_FORMULA_REVISION",
    "AVERAGE_ENDPOINT_ERROR_METRIC_REF",
    "AVERAGE_ENDPOINT_ERROR_PRIMITIVE_SUCCESS_REF",
    "AVERAGE_ENDPOINT_ERROR_UNIT",
    "FARNEBACK_PAIR_PREVIEW_WORKFLOW_SUCCESS_REF",
    "GENERAL_VIDEO_FILE_FARNEBACK_INVENTORY_REVISION",
    "GENERAL_VIDEO_FILE_FARNEBACK_OUTPUT_KIND",
    "GENERAL_VIDEO_FILE_FARNEBACK_PROVIDER_REF",
    "GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REF",
    "GENERAL_VIDEO_FILE_FARNEBACK_QUALITY_POLICY_REVISION",
    "GENERAL_VIDEO_FILE_FARNEBACK_SURFACE_POLICY_REF",
    "GeneralVideoFileFarnebackPreviewQualityVertical",
    "MOTION_STABILIZATION_METRIC_FAMILY_REF",
    "average_endpoint_error_metric_definition",
    "build_general_video_file_farneback_preview_quality_vertical",
    "measure_average_endpoint_error",
]
