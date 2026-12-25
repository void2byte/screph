from __future__ import annotations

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
    NATIVE_SCENE_BOUNDARY_OUTPUT_KIND,
    NATIVE_SCENE_BOUNDARY_PROVIDER_REF,
    build_native_scene_boundary_preview_quality_vertical,
    measure_exact_frame_boundary_f1,
)


def test_exact_native_scene_boundary_surface_has_thresholdless_f1_mapping():
    vertical = build_native_scene_boundary_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    registration = vertical.surface_manifest.entries[0].registration
    coverage = vertical.coverage_table.entries[0]
    definition = vertical.metric_registry.metric(
        EXACT_FRAME_BOUNDARY_F1_METRIC_REF
    )

    assert registration.component_id == NATIVE_SCENE_BOUNDARY_PROVIDER_REF
    assert registration.output_kind == NATIVE_SCENE_BOUNDARY_OUTPUT_KIND
    assert coverage.status is CVQualityCoverageStatus.AVAILABLE
    assert coverage.metric_refs == (EXACT_FRAME_BOUNDARY_F1_METRIC_REF,)
    assert definition is not None
    assert definition.unit == EXACT_FRAME_BOUNDARY_F1_UNIT
    assert definition.direction is CVQualityMetricDirection.HIGHER_IS_BETTER
    assert definition.threshold_profile_ref == ""
    assert vertical.metric_registry.threshold_profiles == ()


def test_exact_frame_boundary_f1_counts_false_positive_and_missed_events():
    measurement = measure_exact_frame_boundary_f1(
        (3, 6, 9),
        (3, 7, 9),
        evaluated_frame_count=12,
        dataset_revision_ref="dataset.synthetic.scene_cuts.v1",
        dataset_slice_ref="slice.synthetic.hard_cuts.v1",
    )

    assert measurement.metric_ref == EXACT_FRAME_BOUNDARY_F1_METRIC_REF
    assert measurement.unit == "ratio"
    assert measurement.sample_count == 12
    assert measurement.value == pytest.approx(2.0 / 3.0)


def test_scene_boundary_metric_and_mapping_fail_closed_on_contract_drift():
    with pytest.raises(ValueError, match="positive ground-truth"):
        measure_exact_frame_boundary_f1(
            (),
            (),
            evaluated_frame_count=12,
            dataset_revision_ref="dataset.synthetic.scene_cuts.v1",
            dataset_slice_ref="slice.synthetic.no_cuts.v1",
        )
    with pytest.raises(ValueError, match="1..frame_count-1"):
        measure_exact_frame_boundary_f1(
            (0,),
            (3,),
            evaluated_frame_count=12,
            dataset_revision_ref="dataset.synthetic.scene_cuts.v1",
            dataset_slice_ref="slice.synthetic.hard_cuts.v1",
        )

    registry = build_default_temporal_provider_registry()

    class SchemaDriftRegistry:
        def descriptors(self):
            return registry.descriptors()

        def resolve_output_schema(self, provider_id, output_kind):
            schema = registry.resolve_output_schema(provider_id, output_kind)
            assert schema is not None
            return replace(schema, schema_version="schema.drift.v2")

    with pytest.raises(ValueError, match="does not match the metric policy"):
        build_native_scene_boundary_preview_quality_vertical(
            SchemaDriftRegistry()
        )
