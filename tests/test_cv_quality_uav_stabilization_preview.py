from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityCoverageStatus,
    CVQualityMetricDirection,
    MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
    MEAN_CORNER_REPROJECTION_ERROR_UNIT,
    UAV_STABILIZATION_OUTPUT_KIND,
    UAV_STABILIZATION_PROVIDER_REF,
    build_uav_stabilization_preview_quality_vertical,
    measure_mean_corner_reprojection_error,
)


_SOURCE_REF = {
    "asset_id": "asset-uav-quality",
    "source_revision": "revision-1",
    "source_frame_ordinal": 0,
}
_TARGET_REF = {
    "asset_id": "asset-uav-quality",
    "source_revision": "revision-1",
    "source_frame_ordinal": 1,
}


def _transform(
    matrix: object,
    **overrides: object,
) -> FrameTransform2D:
    values = {
        "matrix": matrix,
        "model": "similarity",
        "direction": "source_to_target",
        "source_space": "frame_px",
        "target_space": "frame_px",
        "source_frame_ref": _SOURCE_REF,
        "target_frame_ref": _TARGET_REF,
        "source_size": (160, 120),
        "target_size": (160, 120),
        "valid": True,
    }
    values.update(overrides)
    return FrameTransform2D(**values)


def test_exact_uav_stabilization_surface_has_thresholdless_metric_mapping():
    registry = build_temporal_provider_registry(AppMode.UAV)
    vertical = build_uav_stabilization_preview_quality_vertical(registry)
    registration = vertical.surface_manifest.entries[0].registration
    coverage = vertical.coverage_table.entries[0]
    definition = vertical.metric_registry.metric(
        MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
    )

    assert registration.component_id == UAV_STABILIZATION_PROVIDER_REF
    assert registration.output_kind == UAV_STABILIZATION_OUTPUT_KIND
    assert coverage.status is CVQualityCoverageStatus.AVAILABLE
    assert coverage.metric_refs == (
        MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
    )
    assert definition is not None
    assert definition.unit == MEAN_CORNER_REPROJECTION_ERROR_UNIT
    assert definition.direction is CVQualityMetricDirection.LOWER_IS_BETTER
    assert definition.threshold_profile_ref == ""
    assert vertical.metric_registry.threshold_profiles == ()


def test_corner_reprojection_metric_uses_four_typed_frame_corners():
    ground_truth = _transform(np.eye(3, dtype=np.float64))
    predicted = _transform(
        np.asarray(
            ((1.0, 0.0, 3.0), (0.0, 1.0, 4.0), (0.0, 0.0, 1.0)),
            dtype=np.float64,
        )
    )

    measurement = measure_mean_corner_reprojection_error(
        predicted,
        ground_truth,
        dataset_revision_ref="dataset.synthetic.affine_sequences.v1",
        dataset_slice_ref="slice.synthetic.translation.v1",
    )

    assert measurement.metric_ref == (
        MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
    )
    assert measurement.unit == "px"
    assert measurement.sample_count == 4
    assert measurement.value == pytest.approx(5.0)


def test_corner_reprojection_metric_and_policy_fail_closed_on_contract_drift():
    ground_truth = _transform(np.eye(3, dtype=np.float64))
    with pytest.raises(ValueError, match="identities must match"):
        measure_mean_corner_reprojection_error(
            replace(
                ground_truth,
                target_space="stabilized_frame_px",
            ),
            ground_truth,
            dataset_revision_ref="dataset.synthetic.affine_sequences.v1",
            dataset_slice_ref="slice.synthetic.translation.v1",
        )

    registry = build_temporal_provider_registry(AppMode.UAV)

    class SchemaDriftRegistry:
        def descriptors(self):
            return registry.descriptors()

        def resolve_output_schema(self, provider_id, output_kind):
            schema = registry.resolve_output_schema(provider_id, output_kind)
            assert schema is not None
            return replace(schema, schema_version="schema.drift.v2")

    with pytest.raises(ValueError, match="does not match the metric policy"):
        build_uav_stabilization_preview_quality_vertical(
            SchemaDriftRegistry()
        )
