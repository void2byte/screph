from dataclasses import replace
import json
from pathlib import Path

import pytest

from screen_selector.cv.quality import (
    CVQualityAssessment,
    CVQualityArtifactError,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityEvidenceRef,
    CVQualityMetricObservation,
    CVQualityQualificationRecord,
    CVQualityRecordReadResult,
    CVQualityRecordReadStatus,
    CVQualityValidityState,
    SingleQualityRecordArtifactReader,
    canonical_quality_record_bytes,
    decode_quality_record_bytes,
    publish_quality_record,
    read_quality_record_path,
)


def _evidence(**overrides) -> CVQualityEvidenceRef:
    values = {
        "artifact_kind": "typed_temporal_result_evidence",
        "artifact_ref": "temporal-evidence:sha256:" + "a" * 64,
        "content_digest": "sha256:" + "a" * 64,
        "project_ref": "project.screph",
        "project_revision": 4,
        "timeline_id": "timeline-main",
        "timeline_revision": 7,
        "run_id": "run-1",
        "processor_id": "processor-1",
        "implementation_id": "processor-1.impl.v1",
        "runtime_id": "runtime.v1",
        "input_snapshot_hash": "sha256:" + "b" * 64,
        "config_hash": "sha256:" + "c" * 64,
        "recipe_hash": "sha256:" + "d" * 64,
        "selection_kind": "pair",
        "start_frame": 2,
        "end_frame": 3,
        "anchor_frame": 3,
        "output_kind": "motion.pair",
        "output_schema_version": "1.0.0",
        "output_schema_digest": "sha256:" + "e" * 64,
        "alignment": "pair",
        "coordinate_space": "source_frame_px",
        "clock_domain": "timeline_frame",
        "view_kind": "plot",
        "typed_presentation_digest": "sha256:" + "f" * 64,
        "observation_digest": "sha256:" + "1" * 64,
        "observation_count": 1,
    }
    values.update(overrides)
    return CVQualityEvidenceRef(**values)


def _not_evaluated_assessment() -> CVQualityAssessment:
    return CVQualityAssessment(
        evaluation_state=CVQualityEvaluationState.NOT_EVALUATED,
        decision=CVQualityDecision.NOT_EVALUATED,
        evidence_refs=(_evidence(),),
        issue_codes=("quality.evaluation_not_run",),
    )


def _record(**overrides) -> CVQualityQualificationRecord:
    values = {
        "capability_key": "cv.temporal.motion_pair",
        "assessment": _not_evaluated_assessment(),
        "created_at_utc": "2026-07-29T10:00:00Z",
        "valid_from_utc": "2026-07-29T10:00:00Z",
        "valid_until_utc": "2026-08-29T10:00:00Z",
        "executor_ref": "plan40.temporal_evidence_intake.v1",
    }
    values.update(overrides)
    return CVQualityQualificationRecord(**values)


def test_quality_record_round_trip_is_strict_and_content_addressed():
    record = _record()
    encoded = canonical_quality_record_bytes(record)
    restored = decode_quality_record_bytes(encoded)

    assert restored == record
    assert record.record_ref.startswith("cvq:sha256:")
    assert len(record.record_ref) == len("cvq:sha256:") + 64
    assert canonical_quality_record_bytes(record.to_dict()) == encoded

    tampered = json.loads(encoded)
    tampered["capability_key"] = "plausible.other.capability"
    with pytest.raises(ValueError, match="digest mismatch"):
        decode_quality_record_bytes(
            json.dumps(tampered).encode("utf-8")
        )

    unknown = json.loads(encoded)
    unknown["verdict_fallback"] = "pass"
    with pytest.raises(ValueError, match="unexpected"):
        decode_quality_record_bytes(
            json.dumps(unknown).encode("utf-8")
        )

    with pytest.raises(ValueError, match="schema version"):
        replace(record, schema_version=True, record_ref="")


def test_evaluation_completeness_and_verdict_are_separate_fail_closed():
    with pytest.raises(ValueError, match="cannot pass"):
        CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.PARTIAL,
            decision=CVQualityDecision.PASS,
            evidence_refs=(_evidence(),),
            issue_codes=("quality.metric_missing",),
        )

    with pytest.raises(ValueError, match="cannot imply"):
        CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.NOT_EVALUATED,
            decision=CVQualityDecision.WARN,
            evidence_refs=(_evidence(),),
            issue_codes=("quality.evaluation_not_run",),
        )

    with pytest.raises(ValueError, match="cannot imply"):
        CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.FAILED,
            decision=CVQualityDecision.FAIL,
            evidence_refs=(_evidence(),),
            issue_codes=("quality.runner_failed",),
        )

    with pytest.raises(ValueError, match="requires metric observations"):
        CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.PARTIAL,
            decision=CVQualityDecision.FAIL,
            evidence_refs=(_evidence(),),
            issue_codes=("quality.critical_slice_incomplete",),
        )


def test_complete_assessment_requires_exact_metric_and_provenance_refs():
    observation = CVQualityMetricObservation(
        metric_ref="metric.motion.endpoint_error.v1",
        dataset_slice_ref="dataset.synthetic_motion.v1/pair",
        threshold_ref="threshold.motion.preview.v1",
        value=0.25,
        unit="px",
        sample_count=20,
        decision=CVQualityDecision.PASS,
        confidence_lower=0.2,
        confidence_upper=0.3,
    )
    assessment = CVQualityAssessment(
        evaluation_state=CVQualityEvaluationState.COMPLETE,
        decision=CVQualityDecision.PASS,
        evidence_refs=(_evidence(),),
        metric_observations=(observation,),
        evaluation_protocol_ref="protocol.motion_pair.v1",
        dataset_revision_refs=("dataset.synthetic_motion.v1",),
        metric_definition_refs=("metric.motion.endpoint_error.v1",),
        threshold_profile_ref="threshold.motion.preview.v1",
    )

    with pytest.raises(ValueError, match="provenance"):
        _record(assessment=assessment)

    record = _record(
        assessment=assessment,
        code_identity_ref="commit:abc123",
        build_manifest_ref="build:full:sha256:" + "2" * 64,
        environment_profile_ref="performance:reference-cpu-v1",
        environment_qualification_ref="cvpeq:sha256:" + "4" * 64,
        settings_snapshot_ref="settings:sha256:" + "3" * 64,
        executor_ref="quality.runner.v1",
        reviewer_refs=("reviewer:cv-owner",),
    )
    assert record.assessment.decision is CVQualityDecision.PASS
    assert decode_quality_record_bytes(
        canonical_quality_record_bytes(record)
    ).environment_qualification_ref == record.environment_qualification_ref

    legacy = replace(
        record,
        schema_version=1,
        environment_qualification_ref="",
        record_ref="",
    )
    assert "environment_qualification_ref" not in legacy.to_dict()
    assert decode_quality_record_bytes(
        canonical_quality_record_bytes(legacy)
    ) == legacy

    with pytest.raises(ValueError, match="environment_qualification_ref"):
        replace(
            record,
            environment_qualification_ref="plausible-but-unverified",
            record_ref="",
        )


def test_record_validity_is_independent_from_evaluation_state_and_decision():
    record = _record()

    assert record.validity_at(
        "2026-07-29T09:59:59Z"
    ) is CVQualityValidityState.NOT_YET_VALID
    assert record.validity_at(
        "2026-07-30T10:00:00Z"
    ) is CVQualityValidityState.CURRENT
    assert record.validity_at(
        "2026-08-29T10:00:00Z"
    ) is CVQualityValidityState.EXPIRED
    assert record.validity_at(
        "2026-07-30T10:00:00Z",
        superseded_by_ref="cvq:sha256:" + "9" * 64,
    ) is CVQualityValidityState.SUPERSEDED
    assert record.assessment.evaluation_state is (
        CVQualityEvaluationState.NOT_EVALUATED
    )
    assert record.assessment.decision is CVQualityDecision.NOT_EVALUATED


def test_reader_result_never_turns_missing_or_failed_into_available():
    record = _record()
    available = CVQualityRecordReadResult(
        status=CVQualityRecordReadStatus.AVAILABLE,
        requested_ref=record.record_ref,
        record=record,
    )
    assert available.record is record

    for status in (
        CVQualityRecordReadStatus.UNAVAILABLE,
        CVQualityRecordReadStatus.FAILED,
    ):
        result = CVQualityRecordReadResult(
            status=status,
            requested_ref=record.record_ref,
            issue_codes=(f"quality.record_{status.value}",),
        )
        assert result.record is None

    with pytest.raises(ValueError, match="exact record"):
        CVQualityRecordReadResult(
            status=CVQualityRecordReadStatus.AVAILABLE,
            requested_ref=record.record_ref,
            record=replace(
                record,
                capability_key="cv.temporal.other",
                record_ref="",
            ),
        )


def test_quality_owner_contract_remains_qt_and_store_free():
    package = Path("screen_selector/cv/quality")
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(package.glob("*.py"))
    )

    assert "PySide6" not in source
    assert "cv2" not in source
    assert "result_store" not in source
    assert "artifact_store" not in source
    assert "selector.persistence" not in source
    assert "sqlite" not in source.lower()


def test_quality_artifact_publish_readback_and_single_reader(tmp_path):
    record = _record()
    target = tmp_path / "qualification.json"

    receipt = publish_quality_record(record, target)
    direct = read_quality_record_path(
        target,
        expected_ref=record.record_ref,
    )
    injected = SingleQualityRecordArtifactReader(
        record_ref=record.record_ref,
        path=target,
    ).read_quality_record(record.record_ref)

    assert receipt.path == target
    assert receipt.record_ref == record.record_ref
    assert receipt.byte_size == len(target.read_bytes())
    assert receipt.file_sha256.startswith("sha256:")
    assert direct.status is CVQualityRecordReadStatus.AVAILABLE
    assert direct.record == record
    assert injected == direct


def test_quality_artifact_publication_is_idempotent_but_immutable(tmp_path):
    target = tmp_path / "qualification.json"
    record = _record()

    first = publish_quality_record(record, target)
    second = publish_quality_record(record, target)
    assert second == first

    other = _record(capability_key="cv.temporal.other")
    with pytest.raises(CVQualityArtifactError, match="different content"):
        publish_quality_record(other, target)
    assert read_quality_record_path(
        target,
        expected_ref=record.record_ref,
    ).record == record


def test_quality_artifact_reader_reports_missing_tampered_and_unbound(tmp_path):
    record = _record()
    target = tmp_path / "qualification.json"
    reader = SingleQualityRecordArtifactReader(
        record_ref=record.record_ref,
        path=target,
    )

    missing = reader.read_quality_record(record.record_ref)
    assert missing.status is CVQualityRecordReadStatus.UNAVAILABLE
    assert missing.issue_codes == (
        "quality.record_artifact_unavailable",
    )

    publish_quality_record(record, target)
    tampered = json.loads(target.read_text(encoding="utf-8"))
    tampered["capability_key"] = "plausible.other.capability"
    target.write_text(json.dumps(tampered), encoding="utf-8")
    failed = reader.read_quality_record(record.record_ref)
    assert failed.status is CVQualityRecordReadStatus.FAILED
    assert failed.issue_codes == (
        "quality.record_artifact_integrity_failed",
    )

    unbound_ref = "cvq:sha256:" + "8" * 64
    unbound = reader.read_quality_record(unbound_ref)
    assert unbound.status is CVQualityRecordReadStatus.UNAVAILABLE
    assert unbound.issue_codes == ("quality.record_not_bound",)
