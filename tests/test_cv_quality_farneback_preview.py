import numpy as np
import pytest

from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    AVERAGE_ENDPOINT_ERROR_METRIC_REF,
    AVERAGE_ENDPOINT_ERROR_UNIT,
    CVQualityCoverageStatus,
    CVQualityEvaluationAvailability,
    CVQualityEvaluationSpec,
    CVQualityMetricDirection,
    CVQualityThresholdProfile,
    build_general_video_file_farneback_preview_quality_vertical,
    measure_average_endpoint_error,
    resolve_evaluation_spec,
)


def test_owner_approved_farneback_surface_maps_to_thresholdless_aee_metric():
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )

    identity = vertical.surface_manifest.entries[0].identity
    assert identity is not None
    assert identity.app_mode == "general"
    assert identity.execution_role == "sequence_workspace.temporal_pair"
    assert identity.source_kind == "video_file"
    assert identity.backend_profile == "opencv.builtin.cpu"
    assert identity.output_kind == "optical_flow_metric"
    assert identity.output_intent == "preview"
    assert identity.platform_profile == "windows.desktop"
    assert identity.build_profile == "source"
    assert vertical.coverage_table.entries[0].status is (
        CVQualityCoverageStatus.AVAILABLE
    )
    definition = vertical.metric_registry.metric(
        AVERAGE_ENDPOINT_ERROR_METRIC_REF
    )
    assert definition is not None
    assert definition.unit == AVERAGE_ENDPOINT_ERROR_UNIT
    assert definition.threshold_profile_ref == ""
    assert vertical.metric_registry.threshold_profiles == ()


def test_average_endpoint_error_uses_only_explicit_valid_pixels():
    predicted = np.zeros((1, 2, 2), dtype=np.float32)
    ground_truth = np.asarray(
        [[[3.0, 4.0], [6.0, 8.0]]],
        dtype=np.float32,
    )
    valid_mask = np.asarray([[True, False]], dtype=np.bool_)

    measurement = measure_average_endpoint_error(
        predicted,
        ground_truth,
        valid_mask=valid_mask,
        dataset_revision_ref="dataset.flow.synthetic.v1",
        dataset_slice_ref="dataset.flow.synthetic.v1/translation",
    )

    assert measurement.metric_ref == AVERAGE_ENDPOINT_ERROR_METRIC_REF
    assert measurement.value == pytest.approx(5.0)
    assert measurement.unit == "px/frame"
    assert measurement.sample_count == 1


@pytest.mark.parametrize(
    ("predicted", "ground_truth", "valid_mask", "message"),
    (
        (
            np.zeros((1, 1, 2)),
            np.zeros((1, 2, 2)),
            None,
            "shapes",
        ),
        (
            np.zeros((1, 1, 2)),
            np.zeros((1, 1, 2)),
            np.asarray([[1]], dtype=np.int64),
            "boolean",
        ),
        (
            np.zeros((1, 1, 2)),
            np.zeros((1, 1, 2)),
            np.asarray([[False]], dtype=np.bool_),
            "valid pixels",
        ),
        (
            np.asarray([[[np.nan, 0.0]]]),
            np.zeros((1, 1, 2)),
            None,
            "non-finite",
        ),
    ),
)
def test_average_endpoint_error_fails_closed_on_invalid_measurement_input(
    predicted,
    ground_truth,
    valid_mask,
    message,
):
    with pytest.raises((TypeError, ValueError), match=message):
        measure_average_endpoint_error(
            predicted,
            ground_truth,
            valid_mask=valid_mask,
            dataset_revision_ref="dataset.flow.synthetic.v1",
            dataset_slice_ref="dataset.flow.synthetic.v1/translation",
        )


def test_thresholdless_metric_cannot_be_used_for_qualification():
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    spec = CVQualityEvaluationSpec(
        capability_key=vertical.capability_key,
        evaluation_protocol_ref="protocol.flow.aee.v1",
        dataset_revision_refs=("dataset.flow.synthetic.v1",),
        metric_refs=(AVERAGE_ENDPOINT_ERROR_METRIC_REF,),
        threshold_profile_ref="threshold.flow.unapproved.v1",
    )

    resolution = resolve_evaluation_spec(spec, vertical.metric_registry)

    assert resolution.status is CVQualityEvaluationAvailability.UNAVAILABLE
    assert resolution.issue_codes == (
        "quality.metric_threshold_unassigned",
    )


def test_explicit_owner_threshold_profile_can_bind_farneback_vertical():
    base = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    profile = CVQualityThresholdProfile(
        threshold_ref="threshold.motion.farneback.synthetic.preview.v1",
        metric_ref=AVERAGE_ENDPOINT_ERROR_METRIC_REF,
        unit=AVERAGE_ENDPOINT_ERROR_UNIT,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        pass_limit=1.0,
        warn_limit=2.0,
        profile_revision="threshold.motion.farneback.synthetic.preview.v1",
    )
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry(),
        threshold_profile=profile,
    )
    spec = CVQualityEvaluationSpec(
        capability_key=base.capability_key,
        evaluation_protocol_ref="protocol.flow.aee.v1",
        dataset_revision_refs=("dataset.flow.synthetic.v1",),
        metric_refs=(AVERAGE_ENDPOINT_ERROR_METRIC_REF,),
        threshold_profile_ref=profile.threshold_ref,
    )

    resolution = resolve_evaluation_spec(spec, vertical.metric_registry)

    assert resolution.status is CVQualityEvaluationAvailability.AVAILABLE
    assert vertical.metric_registry.threshold_profiles == (profile,)
