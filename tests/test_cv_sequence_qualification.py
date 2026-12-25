from dataclasses import replace
from datetime import datetime, timezone

from screen_selector.cv.quality import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityEvidenceRef,
    CVQualityMetricObservation,
    CVQualityQualificationRecord,
    SingleQualityRecordArtifactReader,
    publish_quality_record,
)
from screen_selector.cv.sequences.adapters.quality import (
    SequenceQualificationAdapter,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.contracts import (
    SequencePresentationStatus,
)
from screen_selector.cv.sequences.contracts import (
    SequenceQualificationMetricObservation,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
    SequenceExperimentLibrarySnapshot,
)
from tests.test_cv_sequence_compare import _CompareQuery, _context
from tests.test_cv_sequence_experiment_persistence import _ready_manifest


def _canonical_manifest():
    manifest = _ready_manifest()
    baseline = replace(
        manifest.baseline,
        input_snapshot_hash="1" * 64,
        config_hash="2" * 64,
        recipe_hash="3" * 64,
    )
    candidate = replace(
        manifest.candidate,
        input_snapshot_hash="1" * 64,
        config_hash="4" * 64,
        recipe_hash="5" * 64,
    )
    return replace(
        manifest,
        baseline=baseline,
        candidate=candidate,
        experiment_id="",
    )


def _evidence(manifest, **overrides):
    selected = manifest.selected_input
    output = next(
        item
        for item in manifest.output_contracts
        if item.output_kind == selected.output_kind
    )
    candidate = manifest.candidate
    values = {
        "artifact_kind": "typed_temporal_result_evidence",
        "artifact_ref": "temporal-evidence:sha256:" + "a" * 64,
        "content_digest": "sha256:" + "a" * 64,
        "project_ref": manifest.project_ref,
        "project_revision": manifest.project_revision,
        "timeline_id": manifest.timeline_id,
        "timeline_revision": manifest.timeline_revision,
        "run_id": candidate.run_id,
        "processor_id": candidate.processor_id,
        "implementation_id": candidate.implementation_id,
        "runtime_id": candidate.runtime_id,
        "input_snapshot_hash": (
            "sha256:" + candidate.input_snapshot_hash
        ),
        "config_hash": "sha256:" + candidate.config_hash,
        "recipe_hash": "sha256:" + candidate.recipe_hash,
        "selection_kind": selected.input_kind,
        "start_frame": selected.start_frame,
        "end_frame": selected.end_frame,
        "anchor_frame": selected.anchor_frame,
        "output_kind": selected.output_kind,
        "output_schema_version": output.schema_version,
        "output_schema_digest": "sha256:" + output.schema_digest,
        "alignment": output.alignment,
        "coordinate_space": output.coordinate_space,
        "clock_domain": output.clock_domain,
        "view_kind": selected.view_kind,
        "typed_presentation_digest": "sha256:" + "b" * 64,
        "observation_digest": "sha256:" + "c" * 64,
        "observation_count": 1,
    }
    values.update(overrides)
    return CVQualityEvidenceRef(**values)


def _record(manifest, *, state="complete", **overrides):
    evidence = overrides.pop("evidence", _evidence(manifest))
    if state == "complete":
        observation = CVQualityMetricObservation(
            metric_ref="metric.motion.endpoint_error.v1",
            dataset_slice_ref="dataset.synthetic.v1/pair",
            threshold_ref="threshold.motion.preview.v1",
            value=0.2,
            unit="px",
            sample_count=20,
            decision=CVQualityDecision.PASS,
        )
        assessment = CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.COMPLETE,
            decision=CVQualityDecision.PASS,
            evidence_refs=(evidence,),
            metric_observations=(observation,),
            evaluation_protocol_ref="protocol.motion_pair.v1",
            dataset_revision_refs=("dataset.synthetic.v1",),
            metric_definition_refs=(
                "metric.motion.endpoint_error.v1",
            ),
            threshold_profile_ref="threshold.motion.preview.v1",
        )
    else:
        assessment = CVQualityAssessment(
            evaluation_state=CVQualityEvaluationState.NOT_EVALUATED,
            decision=CVQualityDecision.NOT_EVALUATED,
            evidence_refs=(evidence,),
            issue_codes=("quality.evaluation_not_run",),
        )
    values = {
        "capability_key": "cv.temporal.motion_pair",
        "assessment": assessment,
        "created_at_utc": "2026-07-29T10:00:00Z",
        "valid_from_utc": "2026-07-29T10:00:00Z",
        "valid_until_utc": "2027-07-29T10:00:00Z",
        "code_identity_ref": "commit:abc123",
        "build_manifest_ref": "build:full",
        "environment_profile_ref": "environment:reference",
        "environment_qualification_ref": "cvpeq:sha256:" + "4" * 64,
        "settings_snapshot_ref": "settings:exact",
        "executor_ref": "quality.runner.v1",
        "reviewer_refs": ("reviewer:cv-owner",),
    }
    values.update(overrides)
    return CVQualityQualificationRecord(**values)


def _linked(manifest, record):
    return replace(
        manifest,
        qualification_record_ref=record.record_ref,
        qualification_status="external_record_linked",
        experiment_id="",
    )


def _adapter(record, path):
    publish_quality_record(record, path)
    return SequenceQualificationAdapter(
        SingleQualityRecordArtifactReader(
            record_ref=record.record_ref,
            path=path,
        ),
        clock=lambda: datetime(
            2026,
            8,
            1,
            tzinfo=timezone.utc,
        ),
    )


def test_sequence_projects_current_complete_owner_record(tmp_path):
    manifest = _canonical_manifest()
    record = _record(manifest)
    projection = _adapter(
        record,
        tmp_path / "quality.json",
    ).project(_linked(manifest, record))

    assert projection.status is SequencePresentationStatus.READY
    assert projection.capability_key == "cv.temporal.motion_pair"
    assert projection.environment_profile_ref == "environment:reference"
    assert projection.environment_qualification_ref == (
        record.environment_qualification_ref
    )
    assert projection.threshold_profile_ref == "threshold.motion.preview.v1"
    assert projection.evaluation_state == "complete"
    assert projection.decision == "pass"
    assert projection.validity_state == "current"
    assert projection.metric_observations == (
        SequenceQualificationMetricObservation(
            metric_ref="metric.motion.endpoint_error.v1",
            dataset_slice_ref="dataset.synthetic.v1/pair",
            threshold_ref="threshold.motion.preview.v1",
            value=0.2,
            unit="px",
            sample_count=20,
            decision="pass",
        ),
    )
    assert not projection.issue_codes


def test_sequence_keeps_not_evaluated_and_expired_records_unavailable(
    tmp_path,
):
    manifest = _canonical_manifest()
    not_evaluated = _record(manifest, state="not_evaluated")
    unavailable = _adapter(
        not_evaluated,
        tmp_path / "not-evaluated.json",
    ).project(_linked(manifest, not_evaluated))
    expired = _record(
        manifest,
        valid_until_utc="2026-07-31T10:00:00Z",
    )
    stale = _adapter(
        expired,
        tmp_path / "expired.json",
    ).project(_linked(manifest, expired))

    assert unavailable.status is SequencePresentationStatus.UNAVAILABLE
    assert unavailable.decision == "not_evaluated"
    assert "quality.evaluation_not_run" in unavailable.issue_codes
    assert stale.status is SequencePresentationStatus.UNAVAILABLE
    assert stale.validity_state == "expired"
    assert "sequence_qualification_record_expired" in stale.issue_codes


def test_sequence_fails_closed_on_record_evidence_identity_mismatch(
    tmp_path,
):
    manifest = _canonical_manifest()
    record = _record(
        manifest,
        evidence=_evidence(
            manifest,
            coordinate_space="plausible_but_wrong_space",
        ),
    )
    projection = _adapter(
        record,
        tmp_path / "mismatch.json",
    ).project(_linked(manifest, record))

    assert projection.status is SequencePresentationStatus.FAILED
    assert projection.decision == ""
    assert projection.issue_codes == (
        "sequence_qualification_evidence_mismatch",
    )


class _ExperimentPersistence:
    def __init__(self, manifest):
        self.manifest = manifest

    def load(self, _context):
        return SequenceExperimentLibrarySnapshot(
            status=SequencePresentationStatus.READY,
            experiments=(self.manifest,),
            artifact_ref=SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
            content_hash="0" * 64,
        )


def test_view_model_exposes_injected_qualification_projection(tmp_path):
    manifest = _canonical_manifest()
    record = _record(manifest)
    linked = _linked(manifest, record)
    query = _CompareQuery()
    model = SequenceWorkspaceViewModel(
        lambda: (),
        query,
        experiment_persistence=_ExperimentPersistence(linked),
        qualification_adapter=_adapter(
            record,
            tmp_path / "view-model.json",
        ),
    )

    snapshot = model.refresh(_context())

    assert len(snapshot.qualification_records) == 1
    assert snapshot.qualification_records[0].experiment_id == (
        linked.experiment_id
    )
    assert snapshot.qualification_records[0].status is (
        SequencePresentationStatus.READY
    )
