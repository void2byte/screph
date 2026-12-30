from dataclasses import replace
from pathlib import Path

import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF,
    SYNTHETIC_FARNEBACK_PREVIEW_PASS_REGRESSION_FACTOR,
    SYNTHETIC_FARNEBACK_PREVIEW_THRESHOLD_REF_PREFIX,
    SYNTHETIC_FARNEBACK_PREVIEW_WARN_REGRESSION_FACTOR,
    build_synthetic_farneback_preview_threshold_profile,
    run_synthetic_farneback_preview_nonrelease_evaluation,
)
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBaselineCaptureError,
    CVQualityBaselineComparisonStatus,
    CVQualityBaselineStatus,
    CVQualityBenchmarkBaseline,
    build_general_video_file_farneback_preview_quality_vertical,
    capture_quality_baseline,
    compare_quality_baseline,
)
from tests.test_cv_quality_40c_farneback import (
    _benchmark_spec,
    _runner,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


_CORPUS_ROOT = (
    Path(__file__).parent / "cv_fixtures" / "quality_synthetic"
)


def _measurement_context():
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
    result = runner.measure(source, spec)
    return vertical, source, spec, result


def _capture_baseline(vertical, spec, result):
    return capture_quality_baseline(
        spec,
        result,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        code_identity_ref="commit:40d-reference",
        build_manifest_ref="build:40d-reference",
        settings_snapshot_ref="settings:40d-reference",
        captured_at_utc="2026-07-29T12:00:00Z",
        metric_registry=vertical.metric_registry,
    )


def test_declared_environment_baseline_is_content_addressed_and_diffable():
    vertical, _source, spec, result = _measurement_context()
    baseline = _capture_baseline(vertical, spec, result)

    assert baseline.status is CVQualityBaselineStatus.OBSERVED_UNAPPROVED
    assert baseline.baseline_ref.startswith("cvqbline:sha256:")
    assert CVQualityBenchmarkBaseline.from_mapping(
        baseline.to_dict()
    ) == baseline
    with pytest.raises(ValueError, match="captured_at_utc"):
        replace(
            baseline,
            captured_at_utc="plausible-but-not-utc",
            baseline_ref="",
        )

    unchanged = compare_quality_baseline(
        baseline,
        spec,
        result,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
    )
    assert unchanged.status is CVQualityBaselineComparisonStatus.AVAILABLE
    assert unchanged.delta == pytest.approx(0.0)

    changed = replace(
        result,
        measurements=(
            replace(
                result.measurements[0],
                value=result.measurements[0].value + 0.25,
            ),
        ),
    )
    delta = compare_quality_baseline(
        baseline,
        spec,
        changed,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
    )
    assert delta.status is CVQualityBaselineComparisonStatus.AVAILABLE
    assert delta.delta == pytest.approx(0.25)
    assert delta.relative_delta is not None


def test_baseline_diff_fails_closed_on_declared_environment_mismatch():
    vertical, _source, spec, result = _measurement_context()
    baseline = _capture_baseline(vertical, spec, result)

    comparison = compare_quality_baseline(
        baseline,
        spec,
        result,
        environment_profile_ref="environment.other.v1",
    )
    assert comparison.status is CVQualityBaselineComparisonStatus.UNAVAILABLE
    assert comparison.issue_codes == (
        "quality.baseline_environment_mismatch",
    )


def test_baseline_capture_does_not_invent_thresholds():
    vertical, _source, spec, result = _measurement_context()
    thresholded_spec = replace(
        spec,
        benchmark_ref="",
        evaluation_spec=replace(
            spec.evaluation_spec,
            threshold_profile_ref="threshold.unapproved.farneback.v1",
        ),
    )

    with pytest.raises(CVQualityBaselineCaptureError) as caught:
        capture_quality_baseline(
            thresholded_spec,
            result,
            environment_profile_ref=(
                SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
            ),
            code_identity_ref="commit:40d-reference",
            build_manifest_ref="build:40d-reference",
            settings_snapshot_ref="settings:40d-reference",
            captured_at_utc="2026-07-29T12:00:00Z",
            metric_registry=vertical.metric_registry,
        )

    assert caught.value.issue_codes == (
        "quality.baseline_threshold_forbidden",
    )


def test_exact_synthetic_baseline_derives_nonrelease_threshold_and_record():
    vertical, source, spec, result = _measurement_context()
    baseline = _capture_baseline(vertical, spec, result)

    profile = build_synthetic_farneback_preview_threshold_profile(baseline)

    assert profile.threshold_ref.startswith(
        SYNTHETIC_FARNEBACK_PREVIEW_THRESHOLD_REF_PREFIX + "."
    )
    assert "non_release_non_ci" in profile.threshold_ref
    assert profile.profile_revision.endswith(baseline.baseline_ref)
    assert profile.pass_limit == pytest.approx(
        baseline.value
        * SYNTHETIC_FARNEBACK_PREVIEW_PASS_REGRESSION_FACTOR
    )
    assert profile.warn_limit == pytest.approx(
        baseline.value
        * SYNTHETIC_FARNEBACK_PREVIEW_WARN_REGRESSION_FACTOR
    )

    reviewed = run_synthetic_farneback_preview_nonrelease_evaluation(
        source,
        baseline,
        build_default_temporal_provider_registry(),
        _CORPUS_ROOT,
        valid_until_utc="2026-07-30T13:00:00Z",
        code_identity_ref="commit:40d-preview-non-release",
        build_manifest_ref="build:40d-preview-non-release",
        settings_snapshot_ref="settings:40d-preview-non-release",
        reviewer_refs=("reviewer:cv-quality-synthetic-preview",),
        clock=lambda: "2026-07-29T13:00:00Z",
    )

    assert reviewed.assessment.evaluation_state.value == "complete"
    assert reviewed.assessment.decision.value == "pass"
    assert reviewed.environment_profile_ref == (
        SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert reviewed.assessment.threshold_profile_ref == profile.threshold_ref
    assert reviewed.assessment.metric_observations[0].threshold_ref == (
        profile.threshold_ref
    )


def test_synthetic_threshold_derivation_fails_closed_on_scope_mismatch():
    vertical, _source, spec, result = _measurement_context()
    baseline = _capture_baseline(vertical, spec, result)

    with pytest.raises(ValueError, match="environment identity mismatch"):
        build_synthetic_farneback_preview_threshold_profile(
            replace(
                baseline,
                environment_profile_ref="environment.production.forbidden.v1",
                baseline_ref="",
            )
        )
    with pytest.raises(ValueError, match="baseline identity mismatch"):
        build_synthetic_farneback_preview_threshold_profile(
            replace(
                baseline,
                unit="plausible-but-wrong-unit",
                baseline_ref="",
            )
        )
    with pytest.raises(ValueError, match="baseline identity mismatch"):
        build_synthetic_farneback_preview_threshold_profile(
            replace(
                baseline,
                corpus_manifest_ref="cvqc:sha256:" + "0" * 64,
                baseline_ref="",
            )
        )
