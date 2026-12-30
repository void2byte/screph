from pathlib import Path

import cv2
import numpy as np
import pytest

from tools.benchmarks.cv_quality import (
    build_synthetic_farneback_evaluator_registry,
    build_synthetic_farneback_preview_benchmark_spec,
)
from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    AVERAGE_ENDPOINT_ERROR_METRIC_REF,
    CVQualityBenchmarkRunError,
    CVQualityBenchmarkRunner,
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
    build_general_video_file_farneback_preview_quality_vertical,
    build_synthetic_affine_corpus_source,
)
from screen_selector.cv.temporal import TemporalExecutionContext
from screen_selector.cv.temporal.processors.optical_flow import (
    FarnebackOpticalFlowProcessor,
    compute_farneback_dense_flow,
)
from tests.cv_fixtures.affine_sequences import make_affine_fixture
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


_CORPUS_ROOT = (
    Path(__file__).parent / "cv_fixtures" / "quality_synthetic"
)


def _packet(sequence: int, image: np.ndarray) -> DecodedFramePacket:
    return DecodedFramePacket(
        sequence,
        SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        None,
        image,
        "BGR",
    )


def _benchmark_spec(capability_key: str):
    return build_synthetic_farneback_preview_benchmark_spec(capability_key)


def _runner(capability_key: str) -> tuple[CVQualityBenchmarkRunner, object]:
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    assert vertical.capability_key == capability_key
    corpus = build_synthetic_affine_corpus_source().manifest
    runner = CVQualityBenchmarkRunner(
        vertical.metric_registry,
        build_synthetic_farneback_evaluator_registry(_CORPUS_ROOT),
        SingleQualityCorpusManifestReader(
            corpus.corpus_ref,
            _CORPUS_ROOT / "corpus.json",
        ),
        DirectoryQualityCorpusArtifactVerifier(_CORPUS_ROOT),
    )
    return runner, vertical


def test_provider_dense_flow_seam_is_deterministic_and_used_by_processor(
    monkeypatch,
):
    fixture = make_affine_fixture(seed=7301, tx=3.0, ty=-2.0)
    previous = cv2.cvtColor(fixture.source_image, cv2.COLOR_BGR2GRAY)
    current = cv2.cvtColor(fixture.target_image, cv2.COLOR_BGR2GRAY)

    first = compute_farneback_dense_flow(previous, current)
    second = compute_farneback_dense_flow(previous, current)

    assert first.shape == (96, 128, 2)
    np.testing.assert_array_equal(first, second)

    import screen_selector.cv.temporal.processors.optical_flow as module

    calls = []
    original = module.compute_farneback_dense_flow

    def spy(previous_gray, current_gray, params=None):
        calls.append((previous_gray.shape, current_gray.shape))
        return original(previous_gray, current_gray, params)

    monkeypatch.setattr(module, "compute_farneback_dense_flow", spy)
    processor = FarnebackOpticalFlowProcessor()
    processor.open(TemporalExecutionContext("run:40c"))
    processor.process(_packet(0, fixture.source_image))
    processor.process(_packet(1, fixture.target_image))

    assert calls == [((96, 128), (96, 128))]


def test_measurement_only_runner_materializes_synthetic_corpus_and_returns_aee():
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )
    runner, _ = _runner(vertical.capability_key)
    spec = _benchmark_spec(vertical.capability_key)

    first = runner.measure(source, spec)
    second = runner.measure(source, spec)

    assert first.state.value == "complete"
    assert first.issue_codes == ()
    assert len(first.measurements) == 1
    measurement = first.measurements[0]
    assert measurement.metric_ref == AVERAGE_ENDPOINT_ERROR_METRIC_REF
    assert measurement.unit == "px/frame"
    assert measurement.dataset_revision_ref == (
        "dataset.synthetic.affine_sequences.v1"
    )
    assert measurement.sample_count > 0
    assert np.isfinite(measurement.value)
    assert second == first


def test_measurement_only_path_cannot_promote_without_threshold():
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )
    runner, _ = _runner(vertical.capability_key)
    spec = _benchmark_spec(vertical.capability_key)

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        runner.run(
            source,
            spec,
            code_identity_ref="commit:40c",
            build_manifest_ref="build:40c",
            environment_profile_ref="environment:synthetic",
            settings_snapshot_ref="settings:synthetic",
            reviewer_refs=("reviewer:cv-owner",),
        )

    assert caught.value.issue_codes == (
        "quality.metric_threshold_unassigned",
    )


def test_measurement_only_runner_fails_closed_on_mismatched_capability():
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    source = _record(_canonical_manifest(), state="not_evaluated")
    runner, _ = _runner(vertical.capability_key)

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        runner.measure(source, _benchmark_spec(vertical.capability_key))

    assert caught.value.issue_codes == (
        "quality.benchmark_capability_mismatch",
    )
