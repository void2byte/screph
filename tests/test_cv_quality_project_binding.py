from datetime import datetime, timezone
from types import SimpleNamespace

from screen_selector.cv.quality import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityMetricObservation,
    CVQualityRecordReadStatus,
    CVQualityReviewError,
    issue_reviewed_quality_record,
    publish_quality_record,
)
from screen_selector.cv.sequences.adapters.quality import (
    SequenceQualificationAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequencePresentationStatus,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.quality_record_artifacts import (
    SelectorProjectQualityRecordReader,
    publish_project_quality_record,
    quality_record_project_artifact_ref,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SequenceExperimentLibrary,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _linked,
    _record,
)
from tests.test_selector_cv_metadata_persistence import (
    _DummyCanvasController,
)


def test_project_owner_resolves_record_and_sequence_consumes_it(tmp_path):
    manifest = _canonical_manifest()
    record = _record(manifest)
    artifact_root = tmp_path / "project.cvdata"
    data_manager = SimpleNamespace(
        current_project_dir=str(tmp_path),
        current_artifact_root_rel=artifact_root.name,
    )
    artifact_ref = quality_record_project_artifact_ref(record.record_ref)
    path = ArtifactStore(artifact_root).resolve_ref(artifact_ref)
    publish_quality_record(record, path)
    reader = SelectorProjectQualityRecordReader(data_manager)

    readback = reader.read_quality_record(record.record_ref)
    projection = SequenceQualificationAdapter(
        reader,
        clock=lambda: datetime(
            2026,
            8,
            1,
            tzinfo=timezone.utc,
        ),
    ).project(_linked(manifest, record))

    assert artifact_ref.startswith("cv/quality/records/")
    assert len(artifact_ref.rsplit("/", 1)[-1]) == 48
    assert readback.status is CVQualityRecordReadStatus.AVAILABLE
    assert readback.record == record
    assert projection.status is SequencePresentationStatus.READY
    assert projection.record_ref == record.record_ref


def test_project_owner_reports_missing_root_without_fallback():
    manifest = _canonical_manifest()
    record = _record(manifest)
    reader = SelectorProjectQualityRecordReader(
        SimpleNamespace(
            current_project_dir="",
            current_artifact_root_rel="",
        )
    )

    result = reader.read_quality_record(record.record_ref)

    assert result.status is CVQualityRecordReadStatus.UNAVAILABLE
    assert result.issue_codes == (
        "quality.project_artifact_root_unavailable",
    )


def test_project_save_preserves_only_strict_linked_quality_records(tmp_path):
    manager = DataManager(_DummyCanvasController())
    manager.current_project_dir = str(tmp_path)
    manager.current_artifact_root_rel = "source_artifacts"
    manifest = _canonical_manifest()
    record = _record(manifest)
    linked = _linked(manifest, record)
    library = SequenceExperimentLibrary(
        project_id=manager.current_project_id,
    ).with_manifest(linked)
    manager.set_current_sequence_experiment_library_state(
        payload=library.to_dict(),
    )
    source_store = ArtifactStore(tmp_path / "source_artifacts")
    publish_quality_record(
        record,
        source_store.resolve_ref(
            quality_record_project_artifact_ref(record.record_ref)
        ),
    )
    project_path = tmp_path / "saved.json"

    assert manager.save_annotations(
        str(project_path),
        project_name="Quality binding",
    )

    readback = SelectorProjectQualityRecordReader(
        manager
    ).read_quality_record(record.record_ref)
    assert readback.status is CVQualityRecordReadStatus.AVAILABLE
    assert readback.record == record
    assert ArtifactStore(tmp_path / "saved_artifacts").resolve_ref(
        quality_record_project_artifact_ref(record.record_ref)
    ).is_file()


def test_project_save_rejects_dangling_linked_quality_record(tmp_path):
    manager = DataManager(_DummyCanvasController())
    manager.current_project_dir = str(tmp_path)
    manager.current_artifact_root_rel = "source_artifacts"
    manifest = _canonical_manifest()
    record = _record(manifest)
    library = SequenceExperimentLibrary(
        project_id=manager.current_project_id,
    ).with_manifest(_linked(manifest, record))
    manager.set_current_sequence_experiment_library_state(
        payload=library.to_dict(),
    )

    saved = manager.save_annotations(
        str(tmp_path / "dangling.json"),
        project_name="Dangling quality binding",
    )

    assert saved is False
    assert manager.current_save_diagnostics["issue_code"] == (
        "quality.project_linked_record_preservation_failed"
    )


def test_reviewed_issuance_preserves_evidence_and_publishes_ready_record(
    tmp_path,
):
    manifest = _canonical_manifest()
    source = _record(manifest, state="not_evaluated")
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
        evidence_refs=source.assessment.evidence_refs,
        metric_observations=(observation,),
        evaluation_protocol_ref="protocol.motion_pair.v1",
        dataset_revision_refs=("dataset.synthetic.v1",),
        metric_definition_refs=("metric.motion.endpoint_error.v1",),
        threshold_profile_ref="threshold.motion.preview.v1",
    )
    reviewed = issue_reviewed_quality_record(
        source,
        assessment,
        created_at_utc="2026-07-29T11:00:00Z",
        valid_from_utc="2026-07-29T11:00:00Z",
        valid_until_utc="2027-07-29T11:00:00Z",
        code_identity_ref="commit:reviewed",
        build_manifest_ref="build:full",
        environment_profile_ref="environment:reference",
        settings_snapshot_ref="settings:exact",
        executor_ref="quality.runner.v1",
        reviewer_refs=("reviewer:cv-owner",),
    )
    data_manager = SimpleNamespace(
        current_project_dir=str(tmp_path),
        current_artifact_root_rel="project_artifacts",
    )
    receipt = publish_project_quality_record(data_manager, reviewed)
    reader = SelectorProjectQualityRecordReader(data_manager)
    projection = SequenceQualificationAdapter(
        reader,
        clock=lambda: "2026-08-01T00:00:00Z",
    ).project(_linked(manifest, reviewed))

    assert reviewed.supersedes_record_ref == source.record_ref
    assert receipt.record_ref == reviewed.record_ref
    assert projection.status is SequencePresentationStatus.READY
    assert projection.decision == "pass"


def test_reviewed_issuance_rejects_changed_evidence_identity():
    manifest = _canonical_manifest()
    source = _record(manifest, state="not_evaluated")
    changed = source.assessment.evidence_refs[0]
    changed = type(changed)(
        **{
            **changed.to_dict(),
            "coordinate_space": "wrong-space",
        }
    )
    assessment = CVQualityAssessment(
        evaluation_state=CVQualityEvaluationState.COMPLETE,
        decision=CVQualityDecision.PASS,
        evidence_refs=(changed,),
        metric_observations=(
            CVQualityMetricObservation(
                metric_ref="metric.motion.endpoint_error.v1",
                dataset_slice_ref="dataset.synthetic.v1/pair",
                threshold_ref="threshold.motion.preview.v1",
                value=0.2,
                unit="px",
                sample_count=20,
                decision=CVQualityDecision.PASS,
            ),
        ),
        evaluation_protocol_ref="protocol.motion_pair.v1",
        dataset_revision_refs=("dataset.synthetic.v1",),
        metric_definition_refs=("metric.motion.endpoint_error.v1",),
        threshold_profile_ref="threshold.motion.preview.v1",
    )

    try:
        issue_reviewed_quality_record(
            source,
            assessment,
            created_at_utc="2026-07-29T11:00:00Z",
            valid_from_utc="2026-07-29T11:00:00Z",
            code_identity_ref="commit:reviewed",
            build_manifest_ref="build:full",
            environment_profile_ref="environment:reference",
            settings_snapshot_ref="settings:exact",
            executor_ref="quality.runner.v1",
            reviewer_refs=("reviewer:cv-owner",),
        )
    except CVQualityReviewError as exc:
        assert "exact source evidence refs" in str(exc)
    else:
        raise AssertionError("changed evidence must be rejected")
