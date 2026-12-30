from pathlib import Path

import numpy as np
import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_MONOCULAR_VO_CASE_REFS,
    SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF,
    SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF,
    build_synthetic_monocular_vo_benchmark_spec,
    build_synthetic_monocular_vo_evaluator_registry,
    measure_synthetic_monocular_vo_preview,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBenchmarkRunError,
    MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
    build_monocular_vo_preview_quality_vertical,
)
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


_CORPUS_ROOT = (
    Path(__file__).parent / "cv_fixtures" / "quality_synthetic_pinhole"
)


def _vertical():
    return build_monocular_vo_preview_quality_vertical(
        build_temporal_provider_registry(AppMode.UAV)
    )


def test_monocular_vo_spec_is_exact_and_measurement_only():
    vertical = _vertical()
    spec = build_synthetic_monocular_vo_benchmark_spec(
        vertical.capability_key
    )
    registration = (
        build_synthetic_monocular_vo_evaluator_registry(_CORPUS_ROOT)
        .resolve_registration(spec.evaluator_ref)
    )

    assert spec.case_refs == SYNTHETIC_MONOCULAR_VO_CASE_REFS
    assert spec.evaluator_ref == SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF
    assert spec.evaluation_spec.metric_refs == (
        MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
    )
    assert spec.evaluation_spec.threshold_profile_ref == ""
    assert spec.repeat_count == 2
    assert spec.network_policy == "deny"
    assert registration is not None
    assert registration.deterministic
    assert not registration.network_access


def test_monocular_vo_measurement_uses_provider_and_is_repeat_stable(
    monkeypatch,
):
    calls = []
    original = CalibratedMonocularVisualOdometryProcessor.process

    def spy(processor, packet):
        calls.append((packet.sequence_number, packet.source_frame_ref))
        return original(processor, packet)

    monkeypatch.setattr(
        CalibratedMonocularVisualOdometryProcessor,
        "process",
        spy,
    )
    registry = build_temporal_provider_registry(AppMode.UAV)
    vertical = build_monocular_vo_preview_quality_vertical(registry)
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )

    result = measure_synthetic_monocular_vo_preview(
        source,
        registry,
        _CORPUS_ROOT,
    )

    assert result.state.value == "complete"
    assert result.issue_codes == ()
    assert len(result.measurements) == 1
    measurement = result.measurements[0]
    assert measurement.metric_ref == (
        MONOCULAR_VO_ROTATION_ERROR_METRIC_REF
    )
    assert measurement.unit == "rad"
    assert measurement.dataset_slice_ref == (
        SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF
    )
    assert measurement.sample_count == len(
        SYNTHETIC_MONOCULAR_VO_CASE_REFS
    )
    assert np.isfinite(measurement.value)
    assert measurement.value >= 0.0
    assert len(calls) == (
        2 * len(SYNTHETIC_MONOCULAR_VO_CASE_REFS) * 2
    )


def test_monocular_vo_measurement_rejects_unrelated_capability():
    registry = build_temporal_provider_registry(AppMode.UAV)
    source = _record(_canonical_manifest(), state="not_evaluated")

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        measure_synthetic_monocular_vo_preview(
            source,
            registry,
            _CORPUS_ROOT,
        )

    assert caught.value.issue_codes == (
        "quality.benchmark_capability_mismatch",
    )
