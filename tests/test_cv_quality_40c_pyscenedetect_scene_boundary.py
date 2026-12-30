from pathlib import Path

import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS,
    SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF,
    SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF,
    build_synthetic_pyscenedetect_scene_boundary_benchmark_spec,
    build_synthetic_pyscenedetect_scene_boundary_evaluator_registry,
    measure_synthetic_pyscenedetect_scene_boundary_preview,
)
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBenchmarkRunError,
    EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
    build_pyscenedetect_scene_boundary_preview_quality_vertical,
)
from screen_selector.cv.temporal.processors.scene_boundary import (
    PySceneDetectContentProcessor,
    pyscenedetect_availability,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


_CORPUS_ROOT = Path(
    "tests/cv_fixtures/quality_synthetic_scene_boundary"
)


def _vertical():
    return build_pyscenedetect_scene_boundary_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )


def test_pyscenedetect_scene_boundary_spec_is_exact_and_measurement_only():
    vertical = _vertical()
    spec = build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
        vertical.capability_key
    )
    registration = (
        build_synthetic_pyscenedetect_scene_boundary_evaluator_registry(
            _CORPUS_ROOT
        ).resolve_registration(spec.evaluator_ref)
    )

    assert spec.case_refs == (
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS
    )
    assert spec.evaluator_ref == (
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF
    )
    assert spec.evaluation_spec.metric_refs == (
        EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
    )
    assert spec.evaluation_spec.threshold_profile_ref == ""
    assert spec.repeat_count == 2
    assert spec.network_policy == "deny"
    assert registration is not None
    assert registration.deterministic
    assert not registration.network_access


def test_pyscenedetect_measurement_is_stable_or_explicitly_unavailable(
    monkeypatch,
):
    calls = []
    original = PySceneDetectContentProcessor.process

    def spy(processor, packet):
        calls.append(packet.sequence_number)
        return original(processor, packet)

    monkeypatch.setattr(
        PySceneDetectContentProcessor,
        "process",
        spy,
    )
    registry = build_default_temporal_provider_registry()
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            registry
        )
    )
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )

    result = measure_synthetic_pyscenedetect_scene_boundary_preview(
        source,
        registry,
        _CORPUS_ROOT,
    )

    if not pyscenedetect_availability()[0]:
        assert result.state.value == "failed"
        assert result.issue_codes == (
            "quality.pyscenedetect_scene_boundary_output_unavailable",
        )
        assert calls == []
        return
    assert result.state.value == "complete"
    assert result.issue_codes == ()
    assert len(result.measurements) == 1
    measurement = result.measurements[0]
    assert measurement.metric_ref == EXACT_FRAME_BOUNDARY_F1_METRIC_REF
    assert measurement.dataset_slice_ref == (
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF
    )
    assert measurement.unit == "ratio"
    assert measurement.sample_count == 42
    assert measurement.value == pytest.approx(1.0)
    assert len(calls) == 84


def test_pyscenedetect_measurement_rejects_unrelated_capability():
    registry = build_default_temporal_provider_registry()
    source = _record(_canonical_manifest(), state="not_evaluated")

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        measure_synthetic_pyscenedetect_scene_boundary_preview(
            source,
            registry,
            _CORPUS_ROOT,
        )

    assert caught.value.issue_codes == (
        "quality.benchmark_capability_mismatch",
    )
