from dataclasses import replace
import json
from pathlib import Path

import pytest

from tools.benchmarks.cv_quality import (
    SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE,
    SYNTHETIC_FARNEBACK_DEV_REFERENCE_WORKLOAD_ID,
    SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF,
    build_synthetic_farneback_dev_reference_environment_observation,
    build_synthetic_farneback_dev_reference_workload_profile,
    issue_synthetic_farneback_dev_reference_environment_qualification,
    run_synthetic_farneback_dev_reference_evaluation,
    validate_synthetic_farneback_dev_reference_environment,
)
from screen_selector.cv.performance_profiles import (
    CV_PERFORMANCE_UNQUALIFIED,
    CVPerformanceEnvironmentRecord,
    CVPerformanceHostProfile,
    CVPerformanceWorkloadProfile,
    build_performance_environment_record,
)
from screen_selector.cv.performance_qualification import (
    CVPerformanceEnvironmentQualificationReadStatus,
    CVPerformanceEnvironmentQualificationRecord,
    CVPerformanceEnvironmentQualificationScope,
    CVPerformanceEnvironmentQualificationValidity,
    canonical_performance_environment_qualification_bytes,
    decode_performance_environment_qualification_bytes,
    read_performance_environment_qualification_path,
)
from screen_selector.cv.performance_qualification_artifact import (
    CVPerformanceEnvironmentQualificationArtifactError,
    SinglePerformanceEnvironmentQualificationArtifactReader,
    publish_performance_environment_qualification,
)
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    build_general_video_file_farneback_preview_quality_vertical,
    capture_quality_baseline,
)
from tests.test_cv_quality_40d_baseline import (
    _capture_baseline,
    _measurement_context,
)


_BUILD_MANIFEST_BYTES = b'{"profiles":{"full":{}}}'
_CATALOG_PATH = Path("tests/cv_fixtures/performance_workloads_v1.json")
_CHECKED_HOST_PATH = Path(
    "tests/cv_fixtures/performance_host_dev_local_unqualified_v1.json"
)
_CORPUS_ROOT = Path("tests/cv_fixtures/quality_synthetic")


def _capability_key() -> str:
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        build_default_temporal_provider_registry()
    )
    return vertical.capability_key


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
        "code_identity": "commit:plan42-dev-reference-clean",
        "qt_version": "6.6.0",
        "display_backend": "windows",
        "display_width_px": 1920,
        "display_height_px": 1080,
        "display_scale_factor": 1.0,
        "font_point_size": 9.0,
        "background_load_profile": (
            SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    }
    values.update(overrides)
    return CVPerformanceHostProfile(**values)


def _environment(
    *,
    host: CVPerformanceHostProfile | None = None,
    workload: CVPerformanceWorkloadProfile | None = None,
    record_id: str = "farneback-dev-reference-observation-v1",
) -> CVPerformanceEnvironmentRecord:
    selected_host = host or _host()
    if workload is None:
        return build_synthetic_farneback_dev_reference_environment_observation(
            selected_host,
            build_default_temporal_provider_registry(),
            record_id=record_id,
            captured_at_utc="2026-07-29T12:00:00Z",
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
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
        issue_synthetic_farneback_dev_reference_environment_qualification(
            environment or _environment(),
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            issued_at_utc="2026-07-29T13:00:00Z",
            valid_from_utc="2026-07-29T13:00:00Z",
            valid_until_utc="2026-08-29T13:00:00Z",
            owner_ref="owner.screen_selector.cv.performance.v1",
            reviewer_refs=("reviewer:cv-performance-owner",),
        )
    )


def _environment_baseline(vertical, spec, measurement, environment):
    return capture_quality_baseline(
        spec,
        measurement,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        captured_at_utc=environment.captured_at_utc,
        metric_registry=vertical.metric_registry,
    )


def test_checked_catalog_has_exact_farneback_dev_reference_workload():
    payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    matching = tuple(
        CVPerformanceWorkloadProfile.from_dict(item)
        for item in payload["profiles"]
        if item["workload_id"]
        == SYNTHETIC_FARNEBACK_DEV_REFERENCE_WORKLOAD_ID
    )

    assert matching == (
        build_synthetic_farneback_dev_reference_workload_profile(
            _capability_key()
        ),
    )


def test_qualification_is_separate_content_addressed_dev_only_decision():
    environment = _environment()
    qualification = _qualification(environment)
    encoded = canonical_performance_environment_qualification_bytes(
        qualification
    )

    assert environment.status == CV_PERFORMANCE_UNQUALIFIED
    assert qualification.record_ref.startswith("cvpeq:sha256:")
    assert qualification.environment_profile_ref == (
        SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert qualification.qualification_scope is (
        CVPerformanceEnvironmentQualificationScope
        .DEV_REFERENCE_ACCURACY_ONLY
    )
    assert qualification.validity_at("2026-08-01T00:00:00Z") is (
        CVPerformanceEnvironmentQualificationValidity.CURRENT
    )
    assert decode_performance_environment_qualification_bytes(
        encoded
    ) == qualification


def test_explicit_qualification_readback_fails_closed(tmp_path):
    qualification = _qualification()
    path = tmp_path / "environment-qualification.json"
    receipt = publish_performance_environment_qualification(
        qualification,
        path,
    )
    repeated = publish_performance_environment_qualification(
        qualification,
        path,
    )
    reader = SinglePerformanceEnvironmentQualificationArtifactReader(
        record_ref=qualification.record_ref,
        path=path,
    )
    available = reader.read_performance_environment_qualification(
        qualification.record_ref
    )
    unbound = reader.read_performance_environment_qualification(
        "cvpeq:sha256:" + "0" * 64
    )
    missing = read_performance_environment_qualification_path(
        tmp_path / "missing.json",
        expected_ref=qualification.record_ref,
    )
    payload = qualification.to_dict()
    payload["owner_ref"] = "owner:tampered"
    path.write_bytes(
        (
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
    )
    tampered = read_performance_environment_qualification_path(
        path,
        expected_ref=qualification.record_ref,
    )

    assert receipt == repeated
    assert receipt.record_ref == qualification.record_ref
    assert receipt.file_sha256.startswith("sha256:")
    assert available.status is (
        CVPerformanceEnvironmentQualificationReadStatus.AVAILABLE
    )
    assert available.record == qualification
    assert unbound.status is (
        CVPerformanceEnvironmentQualificationReadStatus.UNAVAILABLE
    )
    assert unbound.issue_codes == (
        "performance.environment_qualification_not_bound",
    )
    assert missing.status is (
        CVPerformanceEnvironmentQualificationReadStatus.UNAVAILABLE
    )
    assert tampered.status is (
        CVPerformanceEnvironmentQualificationReadStatus.FAILED
    )
    assert tampered.issue_codes == (
        "performance.environment_qualification_integrity_failed",
    )
    with pytest.raises(CVPerformanceEnvironmentQualificationArtifactError):
        publish_performance_environment_qualification(
            qualification,
            path,
        )


def test_checked_dirty_or_uncontrolled_host_cannot_be_qualified():
    checked = CVPerformanceHostProfile.from_dict(
        json.loads(_CHECKED_HOST_PATH.read_text(encoding="utf-8"))
    )
    uncontrolled = _environment(host=checked)
    controlled_but_dirty = _environment(
        host=replace(
            checked,
            background_load_profile=(
                SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
            ),
        )
    )

    with pytest.raises(ValueError, match="background load"):
        _qualification(uncontrolled)
    with pytest.raises(ValueError, match="clean code identity"):
        _qualification(controlled_but_dirty)


def test_dev_reference_validation_rejects_wrong_binding_runtime_and_expiry():
    environment = _environment()
    qualification = _qualification(environment)

    with pytest.raises(ValueError, match="does not match its observation"):
        validate_synthetic_farneback_dev_reference_environment(
            replace(environment, record_id="another-observation"),
            qualification,
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            at_utc="2026-08-01T00:00:00Z",
        )
    with pytest.raises(ValueError, match="scope mismatch"):
        validate_synthetic_farneback_dev_reference_environment(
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
        validate_synthetic_farneback_dev_reference_environment(
            environment,
            qualification,
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            at_utc="2026-09-01T00:00:00Z",
        )


def test_current_dev_reference_unlocks_only_nonrelease_40d_evaluation(
    tmp_path,
):
    vertical, source, spec, measurement = _measurement_context()
    environment = _environment(
        workload=(
            build_synthetic_farneback_dev_reference_workload_profile(
                vertical.capability_key
            )
        )
    )
    baseline = _environment_baseline(
        vertical,
        spec,
        measurement,
        environment,
    )
    qualification = _qualification(environment)
    artifact_path = tmp_path / "dev-reference-qualification.json"
    publish_performance_environment_qualification(
        qualification,
        artifact_path,
    )
    readback = (
        SinglePerformanceEnvironmentQualificationArtifactReader(
            record_ref=qualification.record_ref,
            path=artifact_path,
        ).read_performance_environment_qualification(
            qualification.record_ref
        )
    )

    assert readback.status is (
        CVPerformanceEnvironmentQualificationReadStatus.AVAILABLE
    )
    assert readback.record is not None

    reviewed = run_synthetic_farneback_dev_reference_evaluation(
        source,
        baseline,
        environment,
        readback.record,
        build_default_temporal_provider_registry(),
        _CORPUS_ROOT,
        build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
        evaluated_at_utc="2026-07-29T14:00:00Z",
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        reviewer_refs=("reviewer:cv-quality-synthetic-preview",),
        valid_until_utc="2026-07-30T14:00:00Z",
        clock=lambda: "2026-07-29T14:00:00Z",
    )

    assert reviewed.assessment.evaluation_state.value == "complete"
    assert reviewed.assessment.decision.value == "pass"
    assert reviewed.environment_profile_ref == (
        SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
    )
    assert reviewed.environment_qualification_ref == (
        qualification.record_ref
    )
    assert "non_release_non_ci" in (
        reviewed.assessment.threshold_profile_ref
    )


def test_dev_reference_run_rejects_identity_drift_before_evaluator():
    vertical, source, spec, measurement = _measurement_context()
    environment = _environment(
        workload=(
            build_synthetic_farneback_dev_reference_workload_profile(
                vertical.capability_key
            )
        )
    )
    baseline = _environment_baseline(
        vertical,
        spec,
        measurement,
        environment,
    )

    with pytest.raises(ValueError, match="identity does not match"):
        run_synthetic_farneback_dev_reference_evaluation(
            source,
            baseline,
            environment,
            _qualification(environment),
            build_default_temporal_provider_registry(),
            _CORPUS_ROOT,
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            evaluated_at_utc="2026-07-29T14:00:00Z",
            code_identity_ref="commit:plausible-but-wrong",
            build_manifest_ref=environment.build_profile_manifest_digest,
            settings_snapshot_ref=environment.workload_profile.settings_digest,
            reviewer_refs=("reviewer:cv-quality-synthetic-preview",),
            clock=lambda: "2026-07-29T14:00:00Z",
        )

    with pytest.raises(ValueError, match="baseline identity does not match"):
        run_synthetic_farneback_dev_reference_evaluation(
            source,
            _capture_baseline(vertical, spec, measurement),
            environment,
            _qualification(environment),
            build_default_temporal_provider_registry(),
            _CORPUS_ROOT,
            build_profile_manifest_bytes=_BUILD_MANIFEST_BYTES,
            evaluated_at_utc="2026-07-29T14:00:00Z",
            code_identity_ref=environment.host_profile.code_identity,
            build_manifest_ref=environment.build_profile_manifest_digest,
            settings_snapshot_ref=(
                environment.workload_profile.settings_digest
            ),
            reviewer_refs=("reviewer:cv-quality-synthetic-preview",),
            clock=lambda: "2026-07-29T14:00:00Z",
        )

    other_environment = _environment(
        workload=(
            build_synthetic_farneback_dev_reference_workload_profile(
                "cv.surface:sha256:" + "0" * 64
            )
        ),
        record_id="other-capability-observation",
    )
    with pytest.raises(ValueError, match="exact Farneback workload"):
        _qualification(other_environment)
