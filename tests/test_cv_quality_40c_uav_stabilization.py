from pathlib import Path

import numpy as np
import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_UAV_STABILIZATION_CASE_REFS,
    SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF,
    SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF,
    build_synthetic_uav_stabilization_benchmark_spec,
    build_synthetic_uav_stabilization_evaluator_registry,
    measure_synthetic_uav_stabilization_preview,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBenchmarkRunError,
    MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
    build_uav_stabilization_preview_quality_vertical,
)
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


_CORPUS_ROOT = (
    Path(__file__).parent / "cv_fixtures" / "quality_synthetic"
)


def _vertical():
    return build_uav_stabilization_preview_quality_vertical(
        build_temporal_provider_registry(AppMode.UAV)
    )


def test_uav_stabilization_spec_is_exact_and_measurement_only():
    vertical = _vertical()
    spec = build_synthetic_uav_stabilization_benchmark_spec(
        vertical.capability_key
    )
    registration = (
        build_synthetic_uav_stabilization_evaluator_registry(_CORPUS_ROOT)
        .resolve_registration(spec.evaluator_ref)
    )

    assert spec.case_refs == SYNTHETIC_UAV_STABILIZATION_CASE_REFS
    assert spec.evaluator_ref == SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF
    assert spec.evaluation_spec.metric_refs == (
        MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
    )
    assert spec.evaluation_spec.threshold_profile_ref == ""
    assert spec.repeat_count == 2
    assert spec.network_policy == "deny"
    assert registration is not None
    assert registration.deterministic
    assert not registration.network_access


def test_exact_uav_measurement_uses_provider_and_is_deterministic(monkeypatch):
    calls = []
    original = UavSparseStabilizationProcessor.process

    def spy(processor, packet):
        calls.append((packet.sequence_number, packet.source_frame_ref))
        return original(processor, packet)

    monkeypatch.setattr(UavSparseStabilizationProcessor, "process", spy)
    registry = build_temporal_provider_registry(AppMode.UAV)
    vertical = build_uav_stabilization_preview_quality_vertical(registry)
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )

    first = measure_synthetic_uav_stabilization_preview(
        source,
        registry,
        _CORPUS_ROOT,
    )
    second = measure_synthetic_uav_stabilization_preview(
        source,
        registry,
        _CORPUS_ROOT,
    )

    assert first.state.value == "complete"
    assert first.issue_codes == ()
    assert first == second
    assert len(first.measurements) == 1
    measurement = first.measurements[0]
    assert measurement.metric_ref == (
        MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF
    )
    assert measurement.unit == "px"
    assert measurement.dataset_slice_ref == (
        SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF
    )
    assert measurement.sample_count == (
        4 * len(SYNTHETIC_UAV_STABILIZATION_CASE_REFS)
    )
    assert np.isfinite(measurement.value)
    assert measurement.value >= 0.0
    expected_calls = (
        2
        * 2
        * len(SYNTHETIC_UAV_STABILIZATION_CASE_REFS)
        * 2
    )
    assert len(calls) == expected_calls


def test_uav_measurement_rejects_an_unrelated_capability():
    registry = build_temporal_provider_registry(AppMode.UAV)
    source = _record(_canonical_manifest(), state="not_evaluated")

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        measure_synthetic_uav_stabilization_preview(
            source,
            registry,
            _CORPUS_ROOT,
        )

    assert caught.value.issue_codes == (
        "quality.benchmark_capability_mismatch",
    )
