from dataclasses import replace
import json
from pathlib import Path

import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE,
    SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY,
    SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_WORKLOAD_ID,
    SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF,
    SYNTHETIC_UAV_STABILIZATION_PREVIEW_PASS_REGRESSION_FACTOR,
    SYNTHETIC_UAV_STABILIZATION_PREVIEW_WARN_REGRESSION_FACTOR,
    build_synthetic_uav_stabilization_preview_threshold_profile,
    build_synthetic_uav_stabilization_dev_reference_environment_observation,
    build_synthetic_uav_stabilization_dev_reference_workload_profile,
    capture_synthetic_uav_stabilization_dev_reference_baseline,
    issue_synthetic_uav_stabilization_dev_reference_environment_qualification,
    run_synthetic_uav_stabilization_dev_reference_evaluation,
    synthetic_uav_stabilization_runtime_identity_refs,
    validate_synthetic_uav_stabilization_dev_reference_environment,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.performance_profiles import (
    CV_PERFORMANCE_UNQUALIFIED,
    CVPerformanceEnvironmentRecord,
    CVPerformanceHostProfile,
    CVPerformanceWorkloadProfile,
    build_performance_environment_record,
)
from screen_selector.cv.performance_qualification import (
    CVPerformanceEnvironmentQualificationRecord,
    CVPerformanceEnvironmentQualificationScope,
    CVPerformanceEnvironmentQualificationValidity,
)
from screen_selector.cv.providers.composition import (
    build_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityBaselineStatus,
    build_uav_stabilization_preview_quality_vertical,
)
from tests.test_cv_sequence_qualification import _canonical_manifest, _record


_BUILD_MANIFEST_BYTES = b'{"profiles":{"full":{}}}'
_CATALOG_PATH = Path("tests/cv_fixtures/performance_workloads_v1.json")
_CHECKED_HOST_PATH = Path(
    "tests/cv_fixtures/performance_host_dev_local_unqualified_v1.json"
)
_CORPUS_ROOT = Path("tests/cv_fixtures/quality_synthetic")


def _registry():
    return build_temporal_provider_registry(AppMode.UAV)


def _host(**overrides) -> CVPerformanceHostProfile:
    values = {
        "profile_id": "dev-reference-synthetic-accuracy-v1",
        "os_family": "Windows",
        "os_version": "11",
        "os_build": "10.0.26100",
        "machine_architecture": "AMD64",
        "python_implementation": "CPython",
        "python_version": "3.12.10",
        "cpu_id": "reference-cpu-id",
        "logical_cpu_count": 12,
        "ram_bytes": 32 * 1024**3,
        "gpu_id": "none",
        "gpu_driver_version": "none",
        "gpu_vram_bytes": 0,
        "storage_class": "nvme",
        "build_profile": "full",
        "code_identity": "commit:plan42-uav-dev-reference-clean",
        "qt_version": "6.6.0",
        "display_backend": "windows",
        "display_width_px": 1920,
        "display_height_px": 1080,
        "display_scale_factor": 1.0,
        "font_point_size": 9.0,
        "background_load_profile": (
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    }
    values.update(overrides)
    return CVPerformanceHostProfile(**values)


def _environment(
    *,
    host: CVPerformanceHostProfile | None = None,
    workload: CVPerformanceWorkloadProfile | None = None,
    record_id: str = "sparse-stabilization-dev-reference-observation-v1",
) -> CVPerformanceEnvironmentRecord:
    selected_host = host or _host()
    if workload is None:
        return (
            build_synthetic_uav_stabilization_dev_reference_environment_observation(
                selected_host,
                _registry(),
                record_id=record_id,
                captured_at_utc="2026-07-29T12:00:00Z",
                build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            )
        )
    return build_performance_environment_record(
        record_id=record_id,
        captured_at_utc="2026-07-29T12:00:00Z",
        host_profile=selected_host,
        workload_profile=workload,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
    )


def _qualification(
    environment: CVPerformanceEnvironmentRecord | None = None,
) -> CVPerformanceEnvironmentQualificationRecord:
    return (
        issue_synthetic_uav_stabilization_dev_reference_environment_qualification(
            environment or _environment(),
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            issued_at_utc="2026-07-29T13:00:00Z",
            valid_from_utc="2026-07-29T13:00:00Z",
            valid_until_utc="2026-08-29T13:00:00Z",
            owner_ref="owner.screen_selector.cv.performance.v1",
            reviewer_refs=("reviewer:cv-performance-owner",),
        )
    )


def test_checked_catalog_has_exact_sparse_stabilization_workload():
    vertical = build_uav_stabilization_preview_quality_vertical(_registry())
    payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    matching = tuple(
        CVPerformanceWorkloadProfile.from_dict(item)
        for item in payload["profiles"]
        if item["workload_id"]
        == SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_WORKLOAD_ID
    )

    assert vertical.capability_key == (
        SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY
    )
    assert matching == (
        build_synthetic_uav_stabilization_dev_reference_workload_profile(
            vertical.capability_key
        ),
    )


def test_observation_and_owner_decision_keep_separate_exact_identities():
    environment = _environment()
    qualification = _qualification(environment)

    validate_synthetic_uav_stabilization_dev_reference_environment(
        environment,
        qualification,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        at_utc="2026-08-01T00:00:00Z",
    )

    assert environment.status == CV_PERFORMANCE_UNQUALIFIED
    assert environment.workload_profile == (
        build_synthetic_uav_stabilization_dev_reference_workload_profile(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY
        )
    )
    assert qualification.environment_profile_ref == (
        SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert qualification.qualification_scope is (
        CVPerformanceEnvironmentQualificationScope
        .DEV_REFERENCE_ACCURACY_ONLY
    )
    assert qualification.runtime_identity_refs == (
        synthetic_uav_stabilization_runtime_identity_refs()
    )
    assert qualification.validity_at("2026-08-01T00:00:00Z") is (
        CVPerformanceEnvironmentQualificationValidity.CURRENT
    )


def test_dirty_uncontrolled_or_wrong_capability_environment_is_rejected():
    checked = CVPerformanceHostProfile.from_dict(
        json.loads(_CHECKED_HOST_PATH.read_text(encoding="utf-8"))
    )
    uncontrolled = _environment(host=checked)
    controlled_but_dirty = _environment(
        host=replace(
            checked,
            background_load_profile=(
                SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
            ),
        )
    )
    wrong_capability = _environment(
        workload=(
            build_synthetic_uav_stabilization_dev_reference_workload_profile(
                "cv.surface:sha256:" + "0" * 64
            )
        ),
        record_id="wrong-capability-observation",
    )

    with pytest.raises(ValueError, match="background load"):
        _qualification(uncontrolled)
    with pytest.raises(ValueError, match="clean code identity"):
        _qualification(controlled_but_dirty)
    with pytest.raises(ValueError, match="exact UAV stabilization workload"):
        _qualification(wrong_capability)


def test_validation_rejects_runtime_drift_and_expiry():
    environment = _environment()
    qualification = _qualification(environment)

    with pytest.raises(ValueError, match="scope mismatch"):
        validate_synthetic_uav_stabilization_dev_reference_environment(
            environment,
            replace(
                qualification,
                runtime_identity_refs=("numpy:wrong", "opencv:wrong"),
                record_ref="",
            ),
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            at_utc="2026-08-01T00:00:00Z",
        )
    with pytest.raises(ValueError, match="not current"):
        validate_synthetic_uav_stabilization_dev_reference_environment(
            environment,
            qualification,
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            at_utc="2026-09-01T00:00:00Z",
        )


def test_qualified_measurement_becomes_unapproved_baseline_and_preview_record():
    registry = _registry()
    vertical = build_uav_stabilization_preview_quality_vertical(registry)
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )
    environment = _environment()
    qualification = _qualification(environment)

    baseline = capture_synthetic_uav_stabilization_dev_reference_baseline(
        source,
        environment,
        qualification,
        registry,
        _CORPUS_ROOT,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        captured_at_utc="2026-07-29T14:00:00Z",
    )
    profile = build_synthetic_uav_stabilization_preview_threshold_profile(
        baseline
    )
    reviewed = run_synthetic_uav_stabilization_dev_reference_evaluation(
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

    assert baseline.status is CVQualityBaselineStatus.OBSERVED_UNAPPROVED
    assert baseline.value > 0.0
    assert baseline.environment_profile_ref == (
        SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert baseline.code_identity_ref == environment.host_profile.code_identity
    assert profile.pass_limit == (
        baseline.value
        * SYNTHETIC_UAV_STABILIZATION_PREVIEW_PASS_REGRESSION_FACTOR
    )
    assert profile.warn_limit == (
        baseline.value
        * SYNTHETIC_UAV_STABILIZATION_PREVIEW_WARN_REGRESSION_FACTOR
    )
    assert "non_release_non_ci" in profile.threshold_ref
    assert reviewed.assessment.evaluation_state.value == "complete"
    assert reviewed.assessment.decision.value == "pass"
    assert reviewed.environment_qualification_ref == qualification.record_ref
    assert reviewed.assessment.threshold_profile_ref == profile.threshold_ref
    assert not build_uav_stabilization_preview_quality_vertical(
        registry
    ).metric_registry.threshold_profiles


def test_dev_reference_evaluation_rejects_baseline_identity_drift():
    registry = _registry()
    vertical = build_uav_stabilization_preview_quality_vertical(registry)
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
        capability_key=vertical.capability_key,
    )
    environment = _environment()
    qualification = _qualification(environment)
    baseline = capture_synthetic_uav_stabilization_dev_reference_baseline(
        source,
        environment,
        qualification,
        registry,
        _CORPUS_ROOT,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        captured_at_utc="2026-07-29T14:00:00Z",
    )

    with pytest.raises(ValueError, match="baseline identity does not match"):
        run_synthetic_uav_stabilization_dev_reference_evaluation(
            source,
            replace(
                baseline,
                settings_snapshot_ref="sha256:" + "0" * 64,
                baseline_ref="",
            ),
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
            clock=lambda: "2026-07-29T15:00:00Z",
        )
