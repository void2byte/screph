from dataclasses import replace
import json
from pathlib import Path

import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE,
    SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY,
    SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_WORKLOAD_ID,
    SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF,
    SYNTHETIC_MONOCULAR_VO_PREVIEW_PASS_REGRESSION_FACTOR,
    SYNTHETIC_MONOCULAR_VO_PREVIEW_WARN_REGRESSION_FACTOR,
    build_synthetic_monocular_vo_dev_reference_environment_observation,
    build_synthetic_monocular_vo_dev_reference_workload_profile,
    build_synthetic_monocular_vo_preview_threshold_profile,
    capture_synthetic_monocular_vo_dev_reference_baseline,
    issue_synthetic_monocular_vo_dev_reference_environment_qualification,
    run_synthetic_monocular_vo_dev_reference_evaluation,
    synthetic_monocular_vo_runtime_identity_refs,
    validate_synthetic_monocular_vo_dev_reference_environment,
)
from tools.benchmarks.cv_quality.synthetic_dev_reference import (
    synthetic_dev_reference_settings_digest,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.performance_profiles import (
    CV_PERFORMANCE_UNQUALIFIED,
    CVPerformanceHostProfile,
    CVPerformanceWorkloadProfile,
    build_performance_environment_record,
)
from screen_selector.cv.performance_qualification import (
    CVPerformanceEnvironmentQualificationScope,
)
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBaselineStatus,
    build_monocular_vo_preview_quality_vertical,
)
from tests.test_cv_sequence_qualification import _canonical_manifest, _record


_BUILD_MANIFEST_BYTES = b'{"profiles":{"full":{}}}'
_CATALOG_PATH = Path("tests/cv_fixtures/performance_workloads_v1.json")
_CHECKED_HOST_PATH = Path(
    "tests/cv_fixtures/performance_host_dev_local_unqualified_v1.json"
)
_CORPUS_ROOT = Path(
    "tests/cv_fixtures/quality_synthetic_pinhole"
)


def _registry():
    return build_temporal_provider_registry(AppMode.UAV)


def _controlled_host() -> CVPerformanceHostProfile:
    checked = CVPerformanceHostProfile.from_dict(
        json.loads(_CHECKED_HOST_PATH.read_text(encoding="utf-8"))
    )
    return replace(
        checked,
        code_identity="commit:plan42-monocular-vo-dev-reference-clean",
        background_load_profile=(
            SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    )


def _environment():
    return build_synthetic_monocular_vo_dev_reference_environment_observation(
        _controlled_host(),
        _registry(),
        record_id="monocular-vo-dev-reference-observation-v1",
        captured_at_utc="2026-07-29T12:00:00Z",
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
    )


def _qualification(environment):
    return issue_synthetic_monocular_vo_dev_reference_environment_qualification(
        environment,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        issued_at_utc="2026-07-29T13:00:00Z",
        valid_from_utc="2026-07-29T13:00:00Z",
        valid_until_utc="2026-08-29T13:00:00Z",
        owner_ref="owner.screen_selector.cv.performance.v1",
        reviewer_refs=("reviewer:cv-performance-owner",),
    )


def test_checked_catalog_has_exact_monocular_vo_dev_reference_workload():
    vertical = build_monocular_vo_preview_quality_vertical(_registry())
    payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    matching = tuple(
        CVPerformanceWorkloadProfile.from_dict(item)
        for item in payload["profiles"]
        if item["workload_id"]
        == SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_WORKLOAD_ID
    )

    assert vertical.capability_key == (
        SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY
    )
    assert matching == (
        build_synthetic_monocular_vo_dev_reference_workload_profile(
            vertical.capability_key
        ),
    )


def test_qualified_vo_measurement_becomes_baseline_and_preview_record():
    registry = _registry()
    vertical = build_monocular_vo_preview_quality_vertical(registry)
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )
    environment = _environment()
    qualification = _qualification(environment)

    validate_synthetic_monocular_vo_dev_reference_environment(
        environment,
        qualification,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        at_utc="2026-07-29T14:00:00Z",
    )
    baseline = capture_synthetic_monocular_vo_dev_reference_baseline(
        source,
        environment,
        qualification,
        registry,
        _CORPUS_ROOT,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        captured_at_utc="2026-07-29T14:00:00Z",
    )
    profile = build_synthetic_monocular_vo_preview_threshold_profile(
        baseline
    )
    reviewed = run_synthetic_monocular_vo_dev_reference_evaluation(
        source,
        baseline,
        environment,
        qualification,
        registry,
        _CORPUS_ROOT,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        evaluated_at_utc="2026-07-29T15:00:00Z",
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        reviewer_refs=("reviewer:cv-quality-synthetic-preview",),
        valid_until_utc="2026-07-30T15:00:00Z",
        clock=lambda: "2026-07-29T15:00:00Z",
    )

    assert environment.status == CV_PERFORMANCE_UNQUALIFIED
    assert qualification.qualification_scope is (
        CVPerformanceEnvironmentQualificationScope
        .DEV_REFERENCE_ACCURACY_ONLY
    )
    assert qualification.runtime_identity_refs == (
        synthetic_monocular_vo_runtime_identity_refs()
    )
    assert baseline.status is CVQualityBaselineStatus.OBSERVED_UNAPPROVED
    assert baseline.value > 0.0
    assert baseline.sample_count == 4
    assert baseline.environment_profile_ref == (
        SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert baseline.code_identity_ref == environment.host_profile.code_identity
    assert (
        baseline.build_manifest_ref
        == environment.build_profile_manifest_digest
    )
    assert (
        baseline.settings_snapshot_ref
        == environment.workload_profile.settings_digest
    )
    assert profile.pass_limit == (
        baseline.value
        * SYNTHETIC_MONOCULAR_VO_PREVIEW_PASS_REGRESSION_FACTOR
    )
    assert profile.warn_limit == (
        baseline.value
        * SYNTHETIC_MONOCULAR_VO_PREVIEW_WARN_REGRESSION_FACTOR
    )
    assert "non_release_non_ci" in profile.threshold_ref
    assert reviewed.assessment.evaluation_state.value == "complete"
    assert reviewed.assessment.decision.value == "pass"
    assert reviewed.environment_qualification_ref == qualification.record_ref
    assert reviewed.assessment.threshold_profile_ref == profile.threshold_ref
    assert not build_monocular_vo_preview_quality_vertical(
        registry
    ).metric_registry.threshold_profiles


def test_monocular_vo_qualification_rejects_calibration_drift():
    workload = (
        build_synthetic_monocular_vo_dev_reference_workload_profile(
            SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY
        )
    )
    runtime_parameters = dict(workload.runtime_parameters)
    runtime_parameters["calibration_ref"] = "inline_calibration_sha256:wrong"
    drifted_workload = replace(
        workload,
        runtime_parameters=runtime_parameters,
        settings_digest=synthetic_dev_reference_settings_digest(
            runtime_parameters
        ),
    )
    environment = build_performance_environment_record(
        record_id="monocular-vo-calibration-drift-observation",
        captured_at_utc="2026-07-29T12:00:00Z",
        host_profile=_controlled_host(),
        workload_profile=drifted_workload,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
    )

    with pytest.raises(ValueError, match="exact monocular VO workload"):
        _qualification(environment)
