"""Plan 40A metric policy for the PySceneDetect content provider."""

from __future__ import annotations

from dataclasses import dataclass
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
    PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
    PYSCENEDETECT_BOUNDARY_UNITS,
    PySceneDetectContentProcessor,
    SCENE_BOUNDARY_CLOCK_DOMAIN,
    SCENE_BOUNDARY_COORDINATE_SPACE,
    SCENE_BOUNDARY_OUTPUT_KIND,
)

from .coverage import (
    CVQualityCapabilityMetricPolicy,
    CVQualityCoverageStatus,
    CVQualityCoverageTable,
    build_quality_coverage_table,
)
from .registry import (
    CVQualityMetricDirection,
    CVQualityMetricRegistry,
    CVQualityThresholdProfile,
)
from .scene_boundary_preview import (
    EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
    EXACT_FRAME_BOUNDARY_F1_PRIMITIVE_SUCCESS_REF,
    EXACT_FRAME_BOUNDARY_F1_UNIT,
    SCENE_BOUNDARY_METRIC_FAMILY_REF,
    exact_frame_boundary_f1_metric_definition,
)


PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF = (
    PySceneDetectContentProcessor.processor_id
)
PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND = SCENE_BOUNDARY_OUTPUT_KIND
PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION = (
    PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION
)
PYSCENEDETECT_SCENE_BOUNDARY_SURFACE_POLICY_REF = (
    "policy.cv.surface.general.video_file.pyscenedetect_content_preview."
    "windows_source.v1"
)
PYSCENEDETECT_SCENE_BOUNDARY_INVENTORY_REVISION = (
    "inventory.cv.surface.general.video_file."
    "pyscenedetect_content_preview.v1"
)
PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REF = (
    "policy.cv.quality.general.video_file.pyscenedetect_content_preview."
    "exact_frame_f1.v1"
)
PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REVISION = (
    "quality_policy.general.video_file."
    "pyscenedetect_content_preview.v1"
)
PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF = (
    "success.sequence.scene_boundary.pyscenedetect_schema_valid.v1"
)

_EXPECTED_OUTPUT_FIELDS = (
    TemporalOutputField(
        "score",
        "Boundary score",
        TemporalValueKind.FLOAT,
        unit=PYSCENEDETECT_BOUNDARY_UNITS["score"],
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
class PySceneDetectSceneBoundaryPreviewQualityVertical:
    surface_manifest: CVSurfaceInventoryManifest
    metric_registry: CVQualityMetricRegistry
    coverage_table: CVQualityCoverageTable
    surface_policy: CVSurfaceIdentityPolicy
    metric_policy: CVQualityCapabilityMetricPolicy

    def __post_init__(self) -> None:
        if len(self.surface_manifest.entries) != 1:
            raise ValueError(
                "PySceneDetect quality vertical requires one surface."
            )
        if len(self.coverage_table.entries) != 1:
            raise ValueError(
                "PySceneDetect quality vertical needs one coverage row."
            )
        if (
            self.coverage_table.entries[0].status
            is not CVQualityCoverageStatus.AVAILABLE
        ):
            raise ValueError(
                "PySceneDetect metric coverage must be available."
            )
        definition = self.metric_registry.metric(
            EXACT_FRAME_BOUNDARY_F1_METRIC_REF
        )
        profiles = self.metric_registry.threshold_profiles
        if definition is None:
            raise ValueError(
                "PySceneDetect metric definition is unavailable."
            )
        if not profiles and definition.threshold_profile_ref:
            raise ValueError(
                "PySceneDetect metric threshold identity is incomplete."
            )
        if profiles:
            if len(profiles) != 1:
                raise ValueError(
                    "PySceneDetect accepts one explicit threshold profile."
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
                    "PySceneDetect threshold contract is incompatible."
                )

    @property
    def capability_key(self) -> str:
        return self.surface_manifest.entries[0].capability_key


def _validate_exact_output_schema(
    temporal_provider_registry: object,
) -> None:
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
        PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF,
        PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND,
    )
    if schema is None:
        raise ValueError(
            "PySceneDetect scene-boundary output schema is not registered."
        )
    if (
        schema.schema_version
        != PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION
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
            "PySceneDetect scene-boundary output schema does not match "
            "the metric policy."
        )


def build_pyscenedetect_scene_boundary_preview_quality_vertical(
    temporal_provider_registry: Any,
    *,
    threshold_profile: CVQualityThresholdProfile | None = None,
) -> PySceneDetectSceneBoundaryPreviewQualityVertical:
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
            "threshold_profile does not match PySceneDetect exact-frame "
            "F1 contract."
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
        and item.component_id
        == PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF
        and item.output_kind == PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND
    )
    if len(matches) != 1:
        raise ValueError(
            "expected one exact registered PySceneDetect output."
        )
    registration = matches[0]
    surface_policy = CVSurfaceIdentityPolicy(
        component_kind=registration.component_kind,
        component_id=registration.component_id,
        app_mode=registration.app_mode,
        output_kind=registration.output_kind,
        execution_role="sequence_workspace.temporal_stateful",
        source_kind="video_file",
        backend_profile="pyscenedetect.cpu",
        output_intent="preview",
        platform_profile="windows.desktop",
        build_profile="source",
        policy_ref=PYSCENEDETECT_SCENE_BOUNDARY_SURFACE_POLICY_REF,
    )
    surface_manifest = build_surface_inventory_manifest(
        (registration,),
        (surface_policy,),
        inventory_revision=(
            PYSCENEDETECT_SCENE_BOUNDARY_INVENTORY_REVISION
        ),
    )
    metric_policy = CVQualityCapabilityMetricPolicy(
        capability_key=surface_manifest.entries[0].capability_key,
        metric_family_ref=SCENE_BOUNDARY_METRIC_FAMILY_REF,
        metric_refs=(EXACT_FRAME_BOUNDARY_F1_METRIC_REF,),
        primitive_success_ref=(
            EXACT_FRAME_BOUNDARY_F1_PRIMITIVE_SUCCESS_REF
        ),
        workflow_success_ref=(
            PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF
        ),
        policy_ref=PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REF,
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
        policy_revision=(
            PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REVISION
        ),
    )
    return PySceneDetectSceneBoundaryPreviewQualityVertical(
        surface_manifest=surface_manifest,
        metric_registry=metric_registry,
        coverage_table=coverage_table,
        surface_policy=surface_policy,
        metric_policy=metric_policy,
    )


__all__ = [
    "PYSCENEDETECT_SCENE_BOUNDARY_INVENTORY_REVISION",
    "PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND",
    "PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION",
    "PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WORKFLOW_SUCCESS_REF",
    "PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF",
    "PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REF",
    "PYSCENEDETECT_SCENE_BOUNDARY_QUALITY_POLICY_REVISION",
    "PYSCENEDETECT_SCENE_BOUNDARY_SURFACE_POLICY_REF",
    "PySceneDetectSceneBoundaryPreviewQualityVertical",
    "build_pyscenedetect_scene_boundary_preview_quality_vertical",
]
