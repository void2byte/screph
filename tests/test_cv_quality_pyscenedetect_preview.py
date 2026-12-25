from dataclasses import replace

import pytest

from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityCoverageStatus,
    CVQualityMetricDirection,
    EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
    EXACT_FRAME_BOUNDARY_F1_UNIT,
    PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND,
    PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION,
    PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF,
    build_native_scene_boundary_preview_quality_vertical,
    build_pyscenedetect_scene_boundary_preview_quality_vertical,
)


def test_exact_pyscenedetect_surface_has_thresholdless_f1_mapping():
    registry = build_default_temporal_provider_registry()
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            registry
        )
    )
    native = build_native_scene_boundary_preview_quality_vertical(registry)
    registration = vertical.surface_manifest.entries[0].registration
    coverage = vertical.coverage_table.entries[0]
    definition = vertical.metric_registry.metric(
        EXACT_FRAME_BOUNDARY_F1_METRIC_REF
    )

    assert registration.component_id == (
        PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF
    )
    assert registration.output_kind == (
        PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND
    )
    assert registration.descriptor_ref != (
        native.surface_manifest.entries[0].registration.descriptor_ref
    )
    assert vertical.capability_key != native.capability_key
    assert coverage.status is CVQualityCoverageStatus.AVAILABLE
    assert coverage.metric_refs == (EXACT_FRAME_BOUNDARY_F1_METRIC_REF,)
    assert definition is not None
    assert definition.unit == EXACT_FRAME_BOUNDARY_F1_UNIT
    assert definition.direction is CVQualityMetricDirection.HIGHER_IS_BETTER
    assert definition.threshold_profile_ref == ""
    assert vertical.metric_registry.threshold_profiles == ()


def test_pyscenedetect_mapping_rejects_output_schema_drift():
    registry = build_default_temporal_provider_registry()

    class SchemaDriftRegistry:
        def descriptors(self):
            return registry.descriptors()

        def resolve_output_schema(self, provider_id, output_kind):
            schema = registry.resolve_output_schema(
                provider_id,
                output_kind,
            )
            assert schema is not None
            if provider_id == PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF:
                return replace(
                    schema,
                    schema_version="schema.drift.v2",
                )
            return schema

    schema = registry.resolve_output_schema(
        PYSCENEDETECT_SCENE_BOUNDARY_PROVIDER_REF,
        PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_KIND,
    )
    assert schema is not None
    assert schema.schema_version == (
        PYSCENEDETECT_SCENE_BOUNDARY_OUTPUT_SCHEMA_VERSION
    )

    with pytest.raises(ValueError, match="does not match the metric policy"):
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            SchemaDriftRegistry()
        )
