"""Plan 40A metric policy for native scene-boundary detection."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from numbers import Integral
from typing import Any

from screen_selector.cv.supported_surface import (
    CVSurfaceComponentKind,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryManifest,
    build_surface_inventory_manifest,
    collect_temporal_provider_registrations,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.temporal.processors.scene_boundary import (
    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
    NATIVE_SCENE_BOUNDARY_UNITS,
    NativeSceneDifferenceProcessor,
    SCENE_BOUNDARY_CLOCK_DOMAIN,
    SCENE_BOUNDARY_COORDINATE_SPACE,
    SCENE_BOUNDARY_OUTPUT_KIND,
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


NATIVE_SCENE_BOUNDARY_PROVIDER_REF = (
    NativeSceneDifferenceProcessor.processor_id
)
NATIVE_SCENE_BOUNDARY_OUTPUT_KIND = SCENE_BOUNDARY_OUTPUT_KIND
NATIVE_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION = (
    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION
)
NATIVE_SCENE_BOUNDARY_SURFACE_POLICY_REF = (
    "policy.cv.surface.general.video_file.native_scene_boundary_preview."
    "windows_source.v1"
)
NATIVE_SCENE_BOUNDARY_INVENTORY_REVISION = (
    "inventory.cv.surface.general.video_file."
    "native_scene_boundary_preview.v1"
)
NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REF = (
    "policy.cv.quality.general.video_file.native_scene_boundary_preview."
    "exact_frame_f1.v1"
)
NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REVISION = (
    "quality_policy.general.video_file.native_scene_boundary_preview.v1"
)
SCENE_BOUNDARY_METRIC_FAMILY_REF = "metric_family.scene_boundary.v1"
EXACT_FRAME_BOUNDARY_F1_METRIC_REF = (
    "metric.scene_boundary.f1.exact_frame.v1"
)
EXACT_FRAME_BOUNDARY_F1_FORMULA_REVISION = (
    "formula.scene_boundary.f1.one_to_one_exact_frame.v1"
)
EXACT_FRAME_BOUNDARY_F1_UNIT = "ratio"
EXACT_FRAME_BOUNDARY_F1_PRIMITIVE_SUCCESS_REF = (
    "success.scene_boundary.exact_frame_f1.v1"
)
NATIVE_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF = (
    "success.sequence.scene_boundary.native_schema_valid.v1"
)

_EXPECTED_OUTPUT_FIELDS = (
    TemporalOutputField(
        "score",
        "Boundary score",
        TemporalValueKind.FLOAT,
        unit=NATIVE_SCENE_BOUNDARY_UNITS["score"],
        plottable=True,
    ),
    TemporalOutputField(
        "boundary",
        "Boundary",
        TemporalValueKind.BOOLEAN,
    ),
    TemporalOutputField(
        "algorithm",
        "Algorithm",
        TemporalValueKind.TEXT,
    ),
)


@dataclass(frozen=True, slots=True)
class NativeSceneBoundaryPreviewQualityVertical:
    surface_manifest: CVSurfaceInventoryManifest
    metric_registry: CVQualityMetricRegistry
    coverage_table: CVQualityCoverageTable
    surface_policy: CVSurfaceIdentityPolicy
    metric_policy: CVQualityCapabilityMetricPolicy

    def __post_init__(self) -> None:
        if len(self.surface_manifest.entries) != 1:
            raise ValueError(
                "native scene-boundary quality vertical requires one surface."
            )
        if len(self.coverage_table.entries) != 1:
            raise ValueError(
                "native scene-boundary quality vertical needs one coverage row."
            )
        if (
            self.coverage_table.entries[0].status
            is not CVQualityCoverageStatus.AVAILABLE
        ):
            raise ValueError(
                "native scene-boundary metric coverage must be available."
            )
        definition = self.metric_registry.metric(
            EXACT_FRAME_BOUNDARY_F1_METRIC_REF
        )
        profiles = self.metric_registry.threshold_profiles
        if definition is None:
            raise ValueError(
                "native scene-boundary metric definition is unavailable."
            )
        if not profiles and definition.threshold_profile_ref:
            raise ValueError(
                "native scene-boundary metric threshold identity is "
                "incomplete."
            )
        if profiles:
            if len(profiles) != 1:
                raise ValueError(
                    "native scene-boundary accepts one explicit threshold "
                    "profile."
                )
            profile = profiles[0]
            if (
                definition.threshold_profile_ref != profile.threshold_ref
                or profile.metric_ref
                != EXACT_FRAME_BOUNDARY_F1_METRIC_REF
                or profile.unit != EXACT_FRAME_BOUNDARY_F1_UNIT
                or profile.direction
                is not CVQualityMetricDirection.HIGHER_IS_BETTER
            ):
                raise ValueError(
                    "native scene-boundary threshold contract is "
                    "incompatible."
                )

    @property
    def capability_key(self) -> str:
        return self.surface_manifest.entries[0].capability_key


def exact_frame_boundary_f1_metric_definition(
    *,
    threshold_profile_ref: str = "",
) -> CVQualityMetricDefinition:
    return CVQualityMetricDefinition(
        metric_ref=EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
        unit=EXACT_FRAME_BOUNDARY_F1_UNIT,
        threshold_profile_ref=threshold_profile_ref,
        direction=CVQualityMetricDirection.HIGHER_IS_BETTER,
        definition_revision=EXACT_FRAME_BOUNDARY_F1_FORMULA_REVISION,
    )


def _boundary_frames(
    values: Iterable[int],
    *,
    field_name: str,
    evaluated_frame_count: int,
) -> tuple[int, ...]:
    normalized = []
    for value in tuple(values):
        if isinstance(value, bool) or not isinstance(value, Integral):
            raise TypeError(f"{field_name} must contain integer frame indexes.")
        frame_index = int(value)
        if frame_index <= 0 or frame_index >= evaluated_frame_count:
            raise ValueError(
                f"{field_name} must be inside 1..frame_count-1."
            )
        normalized.append(frame_index)
    if len(normalized) != len(set(normalized)):
        raise ValueError(f"{field_name} must not contain duplicates.")
    return tuple(sorted(normalized))


def measure_exact_frame_boundary_f1(
    predicted_boundary_frames: Iterable[int],
    ground_truth_boundary_frames: Iterable[int],
    *,
    evaluated_frame_count: int,
    dataset_revision_ref: str,
    dataset_slice_ref: str,
) -> CVQualityMetricMeasurement:
    """Measure one-to-one exact-frame boundary F1 on a bounded sequence."""

    if (
        isinstance(evaluated_frame_count, bool)
        or not isinstance(evaluated_frame_count, Integral)
        or int(evaluated_frame_count) < 2
    ):
        raise ValueError("evaluated_frame_count must be an integer >= 2.")
    frame_count = int(evaluated_frame_count)
    predicted = _boundary_frames(
        predicted_boundary_frames,
        field_name="predicted_boundary_frames",
        evaluated_frame_count=frame_count,
    )
    ground_truth = _boundary_frames(
        ground_truth_boundary_frames,
        field_name="ground_truth_boundary_frames",
        evaluated_frame_count=frame_count,
    )
    if not ground_truth:
        raise ValueError(
            "exact-frame boundary F1 requires a positive ground-truth event."
        )
    predicted_set = set(predicted)
    ground_truth_set = set(ground_truth)
    true_positives = len(predicted_set & ground_truth_set)
    false_positives = len(predicted_set - ground_truth_set)
    false_negatives = len(ground_truth_set - predicted_set)
    denominator = (
        2 * true_positives + false_positives + false_negatives
    )
    value = 2.0 * true_positives / float(denominator)
    return CVQualityMetricMeasurement(
        metric_ref=EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
        dataset_revision_ref=dataset_revision_ref,
        dataset_slice_ref=dataset_slice_ref,
        value=value,
        unit=EXACT_FRAME_BOUNDARY_F1_UNIT,
        sample_count=frame_count,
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
        NATIVE_SCENE_BOUNDARY_PROVIDER_REF,
        NATIVE_SCENE_BOUNDARY_OUTPUT_KIND,
    )
    if schema is None:
        raise ValueError(
            "native scene-boundary output schema is not registered."
        )
    if (
        schema.schema_version
        != NATIVE_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION
        or schema.alignment is not TemporalOutputAlignment.FRAME
        or schema.presentation_kinds
        != (
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.PLOT,
        )
        or schema.preferred_presentation
        is not TemporalPresentationKind.PLOT
        or schema.coordinate_space
        != SCENE_BOUNDARY_COORDINATE_SPACE
        or schema.clock_domain != SCENE_BOUNDARY_CLOCK_DOMAIN
        or schema.fields != _EXPECTED_OUTPUT_FIELDS
        or schema.transform_2d is not None
        or schema.pose_3d is not None
        or schema.event is not None
    ):
        raise ValueError(
            "native scene-boundary output schema does not match "
            "the metric policy."
        )


def build_native_scene_boundary_preview_quality_vertical(
    temporal_provider_registry: Any,
    *,
    threshold_profile: CVQualityThresholdProfile | None = None,
) -> NativeSceneBoundaryPreviewQualityVertical:
    if threshold_profile is not None and not isinstance(
        threshold_profile,
        CVQualityThresholdProfile,
    ):
        raise TypeError(
            "threshold_profile must be a typed owner-supplied profile."
        )
    if threshold_profile is not None and (
        threshold_profile.metric_ref != EXACT_FRAME_BOUNDARY_F1_METRIC_REF
        or threshold_profile.unit != EXACT_FRAME_BOUNDARY_F1_UNIT
        or threshold_profile.direction
        is not CVQualityMetricDirection.HIGHER_IS_BETTER
    ):
        raise ValueError(
            "threshold_profile does not match native scene-boundary "
            "exact-frame F1 contract."
        )
    _validate_exact_output_schema(temporal_provider_registry)
    registrations = collect_temporal_provider_registrations(
        temporal_provider_registry,
        app_modes=("general",),
    )
    matches = tuple(
        item
        for item in registrations
        if item.component_kind is CVSurfaceComponentKind.TEMPORAL_PROVIDER
        and item.component_id == NATIVE_SCENE_BOUNDARY_PROVIDER_REF
        and item.output_kind == NATIVE_SCENE_BOUNDARY_OUTPUT_KIND
    )
    if len(matches) != 1:
        raise ValueError(
            "expected one exact registered native scene-boundary output."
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
        policy_ref=NATIVE_SCENE_BOUNDARY_SURFACE_POLICY_REF,
    )
    surface_manifest = build_surface_inventory_manifest(
        (registration,),
        (surface_policy,),
        inventory_revision=NATIVE_SCENE_BOUNDARY_INVENTORY_REVISION,
    )
    metric_policy = CVQualityCapabilityMetricPolicy(
        capability_key=surface_manifest.entries[0].capability_key,
        metric_family_ref=SCENE_BOUNDARY_METRIC_FAMILY_REF,
        metric_refs=(EXACT_FRAME_BOUNDARY_F1_METRIC_REF,),
        primitive_success_ref=(
            EXACT_FRAME_BOUNDARY_F1_PRIMITIVE_SUCCESS_REF
        ),
        workflow_success_ref=(
            NATIVE_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF
        ),
        policy_ref=NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REF,
    )
    metric_registry = CVQualityMetricRegistry(
        metric_definitions=(
            exact_frame_boundary_f1_metric_definition(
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
        policy_revision=NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REVISION,
    )
    return NativeSceneBoundaryPreviewQualityVertical(
        surface_manifest=surface_manifest,
        metric_registry=metric_registry,
        coverage_table=coverage_table,
        surface_policy=surface_policy,
        metric_policy=metric_policy,
    )


__all__ = [
    "EXACT_FRAME_BOUNDARY_F1_FORMULA_REVISION",
    "EXACT_FRAME_BOUNDARY_F1_METRIC_REF",
    "EXACT_FRAME_BOUNDARY_F1_PRIMITIVE_SUCCESS_REF",
    "EXACT_FRAME_BOUNDARY_F1_UNIT",
    "NATIVE_SCENE_BOUNDARY_INVENTORY_REVISION",
    "NATIVE_SCENE_BOUNDARY_OUTPUT_KIND",
    "NATIVE_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION",
    "NATIVE_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF",
    "NATIVE_SCENE_BOUNDARY_PROVIDER_REF",
    "NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REF",
    "NATIVE_SCENE_BOUNDARY_QUALITY_POLICY_REVISION",
    "NATIVE_SCENE_BOUNDARY_SURFACE_POLICY_REF",
    "NativeSceneBoundaryPreviewQualityVertical",
    "SCENE_BOUNDARY_METRIC_FAMILY_REF",
    "build_native_scene_boundary_preview_quality_vertical",
    "exact_frame_boundary_f1_metric_definition",
    "measure_exact_frame_boundary_f1",
]
