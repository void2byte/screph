from __future__ import annotations

from dataclasses import replace
import math

import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityCoverageStatus,
    CVQualityMetricDirection,
    MONOCULAR_VO_OUTPUT_KIND,
    MONOCULAR_VO_PROVIDER_REF,
    MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
    MONOCULAR_VO_ROTATION_ERROR_UNIT,
    build_monocular_vo_preview_quality_vertical,
    measure_camera_pose_rotation_geodesic_error,
)
from screen_selector.cv.temporal.pose import CameraPoseSE3


_SOURCE_REF = {
    "asset_id": "asset-vo-quality",
    "source_revision": "revision-1",
    "source_frame_ordinal": 12,
}
_TARGET_REF = {
    "asset_id": "asset-vo-quality",
    "source_revision": "revision-1",
    "source_frame_ordinal": 0,
}


def _pose(rotation: np.ndarray, **overrides: object) -> CameraPoseSE3:
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation
    values = {
        "matrix": tuple(tuple(float(item) for item in row) for row in matrix),
        "source_frame_ref": _SOURCE_REF,
        "target_frame_ref": _TARGET_REF,
        "calibration_ref": "inline_calibration_sha256:vo-quality",
        "valid": True,
        "inlier_count": 80,
        "sample_count": 100,
    }
    values.update(overrides)
    return CameraPoseSE3(**values)


def test_exact_monocular_vo_surface_has_rotation_only_metric_mapping():
    vertical = build_monocular_vo_preview_quality_vertical(
        build_temporal_provider_registry(AppMode.UAV)
    )
    registration = vertical.surface_manifest.entries[0].registration
    coverage = vertical.coverage_table.entries[0]
    definition = vertical.metric_registry.metric(
        MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
    )

    assert registration.component_id == MONOCULAR_VO_PROVIDER_REF
    assert registration.output_kind == MONOCULAR_VO_OUTPUT_KIND
    assert coverage.status is CVQualityCoverageStatus.AVAILABLE
    assert coverage.metric_refs == (MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,)
    assert definition is not None
    assert definition.unit == MONOCULAR_VO_ROTATION_ERROR_UNIT
    assert definition.direction is CVQualityMetricDirection.LOWER_IS_BETTER
    assert definition.threshold_profile_ref == ""
    assert vertical.metric_registry.threshold_profiles == ()


def test_rotation_geodesic_error_uses_typed_scale_independent_pose():
    angle = math.radians(10.0)
    predicted = _pose(
        np.asarray(
            (
                (math.cos(angle), 0.0, math.sin(angle)),
                (0.0, 1.0, 0.0),
                (-math.sin(angle), 0.0, math.cos(angle)),
            ),
            dtype=np.float64,
        )
    )
    ground_truth = _pose(np.eye(3, dtype=np.float64))

    measurement = measure_camera_pose_rotation_geodesic_error(
        predicted,
        ground_truth,
        dataset_revision_ref="dataset.synthetic.calibrated_vo.v1",
        dataset_slice_ref="slice.synthetic.rotation.v1",
    )

    assert measurement.metric_ref == MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
    assert measurement.unit == "rad"
    assert measurement.sample_count == 1
    assert measurement.value == pytest.approx(angle)


def test_vo_metric_and_mapping_fail_closed_on_identity_or_schema_drift():
    pose = _pose(np.eye(3, dtype=np.float64))
    with pytest.raises(ValueError, match="pose identities must match"):
        measure_camera_pose_rotation_geodesic_error(
            _pose(
                np.eye(3, dtype=np.float64),
                calibration_ref="inline_calibration_sha256:other",
            ),
            pose,
            dataset_revision_ref="dataset.synthetic.calibrated_vo.v1",
            dataset_slice_ref="slice.synthetic.rotation.v1",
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
        build_monocular_vo_preview_quality_vertical(SchemaDriftRegistry())
