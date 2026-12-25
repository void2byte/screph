from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal import TemporalObservation, TemporalRunIssue
from screen_selector.cv.temporal.candidate_apply import (
    apply_reviewed_temporal_track_batch_plan,
    apply_temporal_track_plan,
    build_temporal_track_candidate_set,
    evaluate_temporal_track_apply_eligibility,
    prepare_reviewed_temporal_track_batch_apply,
    prepare_temporal_track_apply,
    TemporalTrackApplyEligibilityStatus,
    TemporalTrackApplyPreflightError,
)
from screen_selector.cv.mode_markup_store import ModeMarkupStore
from screen_selector.cv.sequences.adapters.tracking_review import (
    SequenceTrackingCommandUnavailable,
    SequenceTrackingReviewAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequencePresentationStatus,
    SequenceScope,
)
from screen_selector.cv.tracking.review import (
    TemporalTrackReviewDecision,
)
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.selector.application.temporal_markup_service import (
    TemporalMarkupProjectOwner,
    TemporalMarkupProjectScopeError,
    TemporalMarkupRevisionConflict,
    TemporalMarkupService,
    TemporalMarkupTrackConflict,
)
from screen_selector.selector.application.temporal_track_batch_apply import (
    TemporalTrackBatchApplyService,
    TemporalTrackBatchProposal,
    TemporalTrackBatchProposalItem,
)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.temporal_markup import (
    TemporalTrack,
    TemporalTrackObservation,
)


_TEST_PROJECT_REF = "test-project"
_TEST_PROJECT_GENERATION = 1
_TEST_TIMELINE_ID = "timeline-a"
_TEST_TIMELINE_REVISION = 2
_TEST_SOURCE_REVISIONS = {"asset": "revision"}


def _eligibility_context(
    *,
    project_ref: str = _TEST_PROJECT_REF,
    project_generation: int = _TEST_PROJECT_GENERATION,
) -> dict[str, object]:
    return {
        "current_project_binding": TemporalProjectBinding(
            project_ref,
            project_generation,
        ),
        "current_timeline_id": _TEST_TIMELINE_ID,
        "current_timeline_revision": _TEST_TIMELINE_REVISION,
        "current_revisions": dict(_TEST_SOURCE_REVISIONS),
    }


def _track_payload(
    *,
    track_id: str,
    sequence: int,
) -> dict[str, object]:
    return {
        "schema_version": "screph.temporal.track_observation.bbox.v1",
        "coordinate_space": "source_image_px",
        "clock_domain": "timeline_frame",
        "units": {"confidence": "ratio"},
        "algorithm": "test.tracker",
        "track_id": track_id,
        "bbox": [1 + sequence, 2, 10, 12],
        "bbox_coordinate_contract": {
            "space": "source_image_px",
            "units": "px",
            "origin": "top_left",
            "image_size_px": {"width": 100, "height": 100},
        },
        "state": "tracked",
        "confidence": 1.0,
        "keyframe": sequence == 0,
    }


def _track_output_schema() -> dict[str, object]:
    return {
        "output_kind": "track_observation",
        "schema_version": "screph.temporal.track_observation.bbox.v1",
        "alignment": "frame",
        "presentation_kinds": ["table", "canvas"],
        "preferred_presentation": "table",
        "coordinate_space": "source_image_px",
        "clock_domain": "timeline_frame",
        "fields": [
            {
                "path": "track_id",
                "label": "Track",
                "value_kind": "text",
                "unit": "",
                "role": "entity_id",
                "plottable": False,
                "required": True,
            },
            {
                "path": "state",
                "label": "State",
                "value_kind": "text",
                "unit": "",
                "role": "state",
                "plottable": False,
                "required": True,
            },
            {
                "path": "confidence",
                "label": "Confidence",
                "value_kind": "float",
                "unit": "ratio",
                "role": "confidence",
                "plottable": False,
                "required": True,
            },
            {
                "path": "keyframe",
                "label": "Keyframe",
                "value_kind": "boolean",
                "unit": "",
                "role": "value",
                "plottable": False,
                "required": True,
            },
            {
                "path": "algorithm",
                "label": "Algorithm",
                "value_kind": "text",
                "unit": "",
                "role": "value",
                "plottable": False,
                "required": False,
            },
        ],
    }


def _stored_track_run(tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    refs = [
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(2)
    ]
    writer = store.create_writer(
        run_id="run_tracker",
        processor_id="screph.opencv.tracker_mil.v1",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=2,
        input_snapshot={
            "project_ref": _TEST_PROJECT_REF,
            "project_generation": _TEST_PROJECT_GENERATION,
            "timeline_id": _TEST_TIMELINE_ID,
            "timeline_revision": _TEST_TIMELINE_REVISION,
            "entries": [
                {
                    "sequence_number": index,
                    "source_frame_ref": ref.to_dict(),
                }
                for index, ref in enumerate(refs)
            ],
        },
        provenance={"output_schemas": [_track_output_schema()]},
    )
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                index,
                ref,
                "track_observation",
                _track_payload(track_id="track_1", sequence=index),
            )
            for index, ref in enumerate(refs)
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    return store


def _stored_multi_track_run(
    tmp_path,
    *,
    project_ref=_TEST_PROJECT_REF,
    project_generation=_TEST_PROJECT_GENERATION,
):
    store = TemporalRunStoreService(tmp_path / "multi-runs")
    refs = [
        SourceFrameRef(
            "asset",
            "revision",
            source_frame_ordinal=sequence,
        )
        for sequence in range(2)
    ]
    writer = store.create_writer(
        run_id="run_multi_tracker",
        processor_id="screph.opencv.tracker_mil.v1",
        input_snapshot_id="snapshot",
        input_snapshot_hash="multi_input_hash",
        config_hash="multi_config_hash",
        requested_count=2,
        input_snapshot={
            "project_ref": project_ref,
            "project_generation": project_generation,
            "timeline_id": _TEST_TIMELINE_ID,
            "timeline_revision": _TEST_TIMELINE_REVISION,
            "entries": [
                {
                    "sequence_number": sequence,
                    "source_frame_ref": ref.to_dict(),
                }
                for sequence, ref in enumerate(refs)
            ],
        },
        provenance={"output_schemas": [_track_output_schema()]},
    )
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                sequence,
                refs[sequence],
                "track_observation",
                _track_payload(
                    track_id=track_id,
                    sequence=sequence,
                ),
            )
            for sequence in range(2)
            for track_id in ("track_1", "track_2", "track_3")
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    return store


def _stored_partial_track_run(tmp_path, *, issues=()):
    store = TemporalRunStoreService(tmp_path / "partial-runs")
    refs = [
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(2)
    ]
    writer = store.create_writer(
        run_id="run_partial_tracker",
        processor_id="screph.opencv.tracker_mil.v1",
        input_snapshot_id="partial-snapshot",
        input_snapshot_hash="partial-input-hash",
        config_hash="partial-config-hash",
        requested_count=2,
        input_snapshot={
            "project_ref": _TEST_PROJECT_REF,
            "project_generation": _TEST_PROJECT_GENERATION,
            "timeline_id": _TEST_TIMELINE_ID,
            "timeline_revision": _TEST_TIMELINE_REVISION,
            "entries": [
                {
                    "sequence_number": index,
                    "source_frame_ref": ref.to_dict(),
                }
                for index, ref in enumerate(refs)
            ],
        },
        provenance={"output_schemas": [_track_output_schema()]},
    )
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                refs[0],
                "track_observation",
                _track_payload(track_id="track_1", sequence=0),
            ),
        ),
        visited_count=1,
    )
    writer.checkpoint_counts(
        visited_count=1,
        gap_count=0,
        failed_count=1,
    )
    writer.finish(StoredRunStatus.PARTIAL, issues)
    writer.close()
    return store


def test_temporal_track_requires_preview_then_atomic_selector_apply(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    query = store.query_service()
    markup = TemporalMarkupService(project)

    plan = prepare_temporal_track_apply(
        run_id="run_tracker",
        query_service=query,
        markup_service=markup,
        track_id="track_1",
        label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=query,
        **_eligibility_context(),
    )

    assert plan.preview["observation_count"] == 2
    assert plan.preview["keyframe_count"] == 1
    assert snapshot.revision == 1
    assert snapshot.tracks[0].track_id == "track_1"
    persisted = json.loads(markup.path.read_text(encoding="utf-8"))
    assert persisted["json_role"] == "selector_temporal_markup"
    assert persisted["tracks"][0]["source_run_id"] == "run_tracker"


def test_reviewed_temporal_batch_is_one_selector_transaction(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    run_store = _stored_multi_track_run(tmp_path)
    query = run_store.query_service()
    markup = TemporalMarkupService(project)
    history = ProjectUndoService(project_generation=1)
    markup.bind_project_history(history)
    manual_ref = SourceFrameRef(
        "asset",
        "revision",
        source_frame_ordinal=0,
    )
    markup.apply_track(
        TemporalTrack(
            "track_1",
            "Manual",
            (
                TemporalTrackObservation(
                    manual_ref,
                    (50.0, 60.0, 20.0, 30.0),
                    "tracked",
                    1.0,
                    True,
                    "manual",
                    True,
                ),
            ),
        ),
        expected_revision=0,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "review",
        session_id="tracking-review",
        type_catalog_id="temporal_tracking",
    )
    package = build_temporal_track_candidate_set(
        run_id="run_multi_tracker",
        query_service=query,
        labels={
            "track_1": "Updated",
            "track_2": "Created",
            "track_3": "Rejected",
        },
        **_eligibility_context(),
    )
    review_store.persist_temporal_track_candidates(package)
    decisions = {}
    for candidate in package.candidates:
        decision_value = (
            "rejected" if candidate.track_id == "track_3" else "accepted"
        )
        decision = TemporalTrackReviewDecision(
            decision_id=f"decision-{candidate.track_id}",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision=decision_value,
            reviewer="operator",
            reason_code=(
                "false_positive" if decision_value == "rejected" else ""
            ),
        )
        decisions[candidate.track_id] = (
            review_store.append_temporal_track_review_decision(decision)
        )

    plan = prepare_reviewed_temporal_track_batch_apply(
        run_id="run_multi_tracker",
        source_id=package.source_id,
        query_service=query,
        review_store=review_store,
        markup_service=markup,
        **_eligibility_context(),
    )

    assert plan.selector_plan.preview.create_count == 1
    assert plan.selector_plan.preview.update_count == 1
    assert plan.selector_plan.preview.rejected_count == 1
    assert plan.selector_plan.preview.protected_manual_count == 1
    snapshot = apply_reviewed_temporal_track_batch_plan(
        plan,
        query_service=query,
        review_store=review_store,
        markup_service=markup,
        **_eligibility_context(),
    )
    assert snapshot.revision == 2
    assert {item.track_id for item in snapshot.tracks} == {
        "track_1",
        "track_2",
    }
    updated = next(item for item in snapshot.tracks if item.track_id == "track_1")
    assert updated.observations[0].protected is True
    assert updated.observations[0].bbox == (50.0, 60.0, 20.0, 30.0)
    assert (
        updated.metadata["tracking_review_decision_id"]
        == decisions["track_1"].decision_id
    )
    assert history.stack.count() == 2
    assert history.undo().ok
    assert tuple(item.track_id for item in markup.snapshot().tracks) == (
        "track_1",
    )


@pytest.mark.parametrize(
    ("protected", "issue_code"),
    (
        (False, "temporal_tracking_touched_track_changed"),
        (True, "temporal_tracking_protected_observations_changed"),
    ),
)
def test_temporal_batch_commit_reports_typed_track_conflicts(
    tmp_path,
    protected,
    issue_code,
):
    markup = TemporalMarkupService(tmp_path / "project.json")
    source_ref = SourceFrameRef(
        "asset",
        "revision",
        source_frame_ordinal=0,
    )
    existing = TemporalTrack(
        "track_1",
        "Existing",
        (
            TemporalTrackObservation(
                source_ref,
                (1.0, 2.0, 10.0, 12.0),
                "tracked",
                1.0,
                protected,
                "manual" if protected else "cv_candidate",
                protected,
            ),
        ),
    )
    markup.apply_track(existing, expected_revision=0)
    proposal = TemporalTrackBatchProposal(
        run_id="run_tracker",
        candidate_set_digest="sha256:" + "a" * 64,
        accepted=(
            TemporalTrackBatchProposalItem(
                candidate_id="track_1",
                review_decision_id="decision_1",
                track=TemporalTrack(
                    "track_1",
                    "Reviewed",
                    (
                        TemporalTrackObservation(
                            source_ref,
                            (3.0, 4.0, 10.0, 12.0),
                        ),
                    ),
                    source_run_id="run_tracker",
                ),
            ),
        ),
    )
    service = TemporalTrackBatchApplyService(markup)
    plan = service.preview(proposal)
    changed_observation = TemporalTrackObservation(
        source_ref,
        (50.0, 60.0, 10.0, 12.0),
        "tracked",
        1.0,
        protected,
        "manual" if protected else "cv_candidate",
        protected,
    )
    markup.apply_track(
        TemporalTrack(
            "track_1",
            "Changed",
            (changed_observation,),
        ),
        expected_revision=1,
    )

    with pytest.raises(TemporalMarkupTrackConflict) as conflict:
        service.commit(plan)

    assert conflict.value.issue_code == issue_code


def test_sequence_tracking_review_adapter_reaches_one_selector_batch(tmp_path):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    binding = {"value": TemporalProjectBinding(project_ref, 4)}
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: binding["value"],
        current_revisions=lambda _context: {"asset": "revision"},
    )
    labels = {
        "track_1": "Vehicle",
        "track_2": "Person",
        "track_3": "False positive",
    }

    unstarted = adapter.preview_batch(context, "run_multi_tracker")
    assert unstarted.status is SequencePresentationStatus.UNAVAILABLE
    assert unstarted.issue_codes == (
        "temporal_tracking_review_package_unavailable",
    )
    accepted = adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
        labels=labels,
    )
    missing_preview = adapter.preview_batch(
        context,
        "run_multi_tracker",
    )
    assert (
        missing_preview.status
        is SequencePresentationStatus.UNAVAILABLE
    )
    assert missing_preview.issue_codes == (
        "temporal_tracking_review_incomplete",
    )
    assert missing_preview.missing_candidate_ids == ("track_3",)
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="deferred",
        reason_code="needs_second_pass",
        labels=labels,
    )
    deferred_preview = adapter.preview_batch(
        context,
        "run_multi_tracker",
    )
    assert deferred_preview.missing_candidate_ids == ()
    assert deferred_preview.deferred_candidate_ids == ("track_3",)
    rejected = adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
        labels=labels,
    )
    plan = adapter.prepare_batch(context, "run_multi_tracker")

    assert len(accepted.decisions) == 2
    assert len(rejected.decisions) == 1
    assert plan.selector_plan.preview.create_count == 2
    assert plan.selector_plan.preview.rejected_count == 1
    markup.apply_track(
        plan.selector_plan.tracks[0],
        expected_revision=0,
    )
    with pytest.raises(
        SequenceTrackingCommandUnavailable,
        match="changed after batch preview",
    ) as conflict:
        adapter.apply_batch(context, plan)
    assert conflict.value.issue_code == (
        "temporal_tracking_touched_track_changed"
    )
    assert conflict.value.status is SequencePresentationStatus.STALE
    recovered_plan = adapter.prepare_batch(
        context,
        "run_multi_tracker",
    )
    applied = adapter.apply_batch(context, recovered_plan)
    assert applied.revision == 2
    assert applied.track_ids == ("track_1", "track_2")
    assert len(review_store.list_temporal_track_review_decisions()) == 4
    binding["value"] = TemporalProjectBinding(project_ref, 5)
    with pytest.raises(RuntimeError, match="context changed"):
        adapter.record_decision(
            context,
            "run_multi_tracker",
            ("track_1",),
            decision="accepted",
            labels=labels,
        )


def test_sequence_identity_reassign_invalidates_accepted_review_before_apply(
    tmp_path,
):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    binding = {"value": TemporalProjectBinding(project_ref, 4)}
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: binding["value"],
        current_revisions=lambda _context: {"asset": "revision"},
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
    )
    applied = adapter.apply_batch(
        context,
        adapter.prepare_batch(context, "run_multi_tracker"),
    )
    assert applied.revision == 1

    preview = adapter.preview_identity_reassign(
        context,
        "run_multi_tracker",
        "track_1",
        "vehicle_7",
    )
    assert preview.eligible is True
    assert preview.source_track_id == "track_1"
    assert preview.target_track_id == "vehicle_7"
    assert preview.lineage is not None

    result = adapter.apply_identity_reassign(context, preview)

    assert result.revision == 2
    assert result.invalidation_decision_id.startswith("tracking-identity-")
    assert markup.snapshot().tracks[0].track_id == "vehicle_7"
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id="run_multi_tracker",
    )["track_1"]
    assert latest.decision == "rejected"
    assert latest.reason_code == "identity_reassigned"
    assert preview.lineage.operation in latest.notes

    repeated = adapter.preview_identity_reassign(
        context,
        "run_multi_tracker",
        "track_1",
        "vehicle_8",
    )
    assert repeated.status is SequencePresentationStatus.UNAVAILABLE
    assert repeated.issue_codes == (
        "temporal_tracking_identity_review_required",
    )


def test_sequence_identity_merge_requires_explicit_overlap_policy_and_invalidates_reviews(
    tmp_path,
):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    binding = {"value": TemporalProjectBinding(project_ref, 4)}
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: binding["value"],
        current_revisions=lambda _context: {"asset": "revision"},
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
    )
    applied = adapter.apply_batch(
        context,
        adapter.prepare_batch(context, "run_multi_tracker"),
    )
    assert applied.revision == 1
    secondary_ref = next(
        item for item in markup.snapshot().tracks if item.track_id == "track_2"
    ).observations[0].source_frame_ref
    markup.upsert_keyframe(
        "track_2",
        TemporalTrackObservation(
            secondary_ref,
            (40.0, 50.0, 10.0, 12.0),
        ),
        expected_revision=applied.revision,
    )

    rejected_overlap = adapter.preview_identity_merge(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
    )
    assert rejected_overlap.status is SequencePresentationStatus.UNAVAILABLE
    assert rejected_overlap.issue_codes == (
        "temporal_tracking_identity_overlap_unresolved",
    )

    preview = adapter.preview_identity_merge(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        overlap_policy="prefer_primary",
    )
    assert preview.eligible is True
    assert preview.source_track_ids == ("track_1", "track_2")
    assert preview.lineage is not None
    assert preview.lineage.operation == "merge"
    assert preview.canonical_revision == 2

    result = adapter.apply_identity_merge(context, preview)

    assert result.revision == 3
    assert len(result.invalidation_decision_ids) == 2
    assert {
        item.track_id for item in markup.snapshot().tracks
    } == {"track_1"}
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id="run_multi_tracker",
    )
    assert latest["track_1"].decision == "rejected"
    assert latest["track_2"].decision == "rejected"
    assert latest["track_1"].reason_code == "identity_merged"
    assert preview.lineage.operation in latest["track_1"].notes

    reloaded = TemporalMarkupService(project_ref).snapshot()
    assert reloaded.revision == 3
    merged = reloaded.tracks[0]
    assert merged.identity_lineage == preview.lineage
    repeated = adapter.preview_identity_merge(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        overlap_policy="prefer_primary",
    )
    assert repeated.status is SequencePresentationStatus.UNAVAILABLE
    assert repeated.issue_codes == (
        "temporal_tracking_identity_review_required",
    )


def test_sequence_identity_merge_revalidates_canonical_revision_before_invalidation(
    tmp_path,
):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: TemporalProjectBinding(project_ref, 4),
        current_revisions=lambda _context: {"asset": "revision"},
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
    )
    adapter.apply_batch(
        context,
        adapter.prepare_batch(context, "run_multi_tracker"),
    )
    preview = adapter.preview_identity_merge(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        overlap_policy="prefer_primary",
    )
    first_ref = markup.snapshot().tracks[0].observations[0].source_frame_ref
    markup.set_observation_state(
        "track_1",
        first_ref,
        "occluded",
        expected_revision=markup.snapshot().revision,
    )

    with pytest.raises(
        SequenceTrackingCommandUnavailable,
        match="Canonical identity revision changed",
    ) as conflict:
        adapter.apply_identity_merge(context, preview)
    assert conflict.value.issue_code == (
        "temporal_tracking_identity_canonical_revision_changed"
    )
    assert conflict.value.status is SequencePresentationStatus.STALE
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id="run_multi_tracker",
    )
    assert latest["track_1"].decision == "accepted"
    assert latest["track_2"].decision == "accepted"


def test_sequence_identity_split_previews_both_sides_and_invalidates_review(
    tmp_path,
):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: TemporalProjectBinding(project_ref, 4),
        current_revisions=lambda _context: {"asset": "revision"},
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
    )
    applied = adapter.apply_batch(
        context,
        adapter.prepare_batch(context, "run_multi_tracker"),
    )
    assert applied.revision == 1

    invalid_boundary = adapter.preview_identity_split(
        context,
        "run_multi_tracker",
        "track_1",
        0,
        "track_1_right",
    )
    assert invalid_boundary.status is SequencePresentationStatus.UNAVAILABLE
    assert invalid_boundary.issue_codes == (
        "temporal_tracking_identity_split_unavailable",
    )

    preview = adapter.preview_identity_split(
        context,
        "run_multi_tracker",
        "track_1",
        1,
        "track_1_right",
    )
    assert preview.eligible is True
    assert preview.left_observation_count == 1
    assert preview.right_observation_count == 1
    assert tuple(item.role for item in preview.lineages) == (
        "left",
        "right",
    )

    result = adapter.apply_identity_split(context, preview)

    assert result.revision == 2
    assert result.split_ordinal == 1
    assert {
        item.track_id for item in markup.snapshot().tracks
    } == {"track_1", "track_1_right", "track_2"}
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id="run_multi_tracker",
    )["track_1"]
    assert latest.decision == "rejected"
    assert latest.reason_code == "identity_split"
    assert '"split_ordinal":1' in latest.notes

    reloaded = TemporalMarkupService(project_ref).snapshot()
    split_tracks = {
        item.track_id: item
        for item in reloaded.tracks
        if item.track_id in {"track_1", "track_1_right"}
    }
    assert split_tracks["track_1"].identity_lineage == preview.lineages[0]
    assert (
        split_tracks["track_1_right"].identity_lineage
        == preview.lineages[1]
    )
    repeated = adapter.preview_identity_split(
        context,
        "run_multi_tracker",
        "track_1",
        1,
        "track_1_other",
    )
    assert repeated.status is SequencePresentationStatus.UNAVAILABLE
    assert repeated.issue_codes == (
        "temporal_tracking_identity_review_required",
    )


def test_sequence_identity_split_revalidates_revision_before_invalidation(
    tmp_path,
):
    project_ref = str(tmp_path / "project.json")
    run_store = _stored_multi_track_run(
        tmp_path,
        project_ref=project_ref,
        project_generation=4,
    )
    review_store = ModeMarkupStore.at(
        tmp_path / "sequence-review",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    markup = TemporalMarkupService(project_ref)
    context = SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )
    adapter = SequenceTrackingReviewAdapter(
        query_service=run_store.query_service(),
        review_owner=review_store,
        markup_service=lambda: markup,
        project_binding=lambda: TemporalProjectBinding(project_ref, 4),
        current_revisions=lambda _context: {"asset": "revision"},
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_1", "track_2"),
        decision="accepted",
    )
    adapter.record_decision(
        context,
        "run_multi_tracker",
        ("track_3",),
        decision="rejected",
        reason_code="false_positive",
    )
    adapter.apply_batch(
        context,
        adapter.prepare_batch(context, "run_multi_tracker"),
    )
    preview = adapter.preview_identity_split(
        context,
        "run_multi_tracker",
        "track_1",
        1,
        "track_1_right",
    )
    other = next(
        item
        for item in markup.snapshot().tracks
        if item.track_id == "track_2"
    )
    markup.set_observation_state(
        "track_2",
        other.observations[0].source_frame_ref,
        "occluded",
        expected_revision=markup.snapshot().revision,
    )

    with pytest.raises(
        SequenceTrackingCommandUnavailable,
        match="Canonical identity revision changed",
    ) as conflict:
        adapter.apply_identity_split(context, preview)
    assert conflict.value.status is SequencePresentationStatus.STALE
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id="run_multi_tracker",
    )["track_1"]
    assert latest.decision == "accepted"


def test_reviewed_temporal_batch_revalidates_latest_decisions(tmp_path):
    run_store = _stored_track_run(tmp_path)
    query = run_store.query_service()
    markup = TemporalMarkupService(tmp_path / "project.json")
    review_store = ModeMarkupStore.at(
        tmp_path / "review",
        session_id="tracking-review",
        type_catalog_id="temporal_tracking",
    )
    package = build_temporal_track_candidate_set(
        run_id="run_tracker",
        query_service=query,
        **_eligibility_context(),
    )
    review_store.persist_temporal_track_candidates(package)
    candidate = package.candidates[0]
    review_store.append_temporal_track_review_decision(
        TemporalTrackReviewDecision(
            decision_id="decision-accepted",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision="accepted",
            reviewer="operator",
        )
    )
    plan = prepare_reviewed_temporal_track_batch_apply(
        run_id="run_tracker",
        source_id=package.source_id,
        query_service=query,
        review_store=review_store,
        markup_service=markup,
        **_eligibility_context(),
    )
    review_store.append_temporal_track_review_decision(
        TemporalTrackReviewDecision(
            decision_id="decision-rejected",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision="rejected",
            reviewer="operator",
            reason_code="changed_after_preview",
        )
    )

    with pytest.raises(
        TemporalTrackApplyPreflightError,
        match="decisions changed",
    ):
        apply_reviewed_temporal_track_batch_plan(
            plan,
            query_service=query,
            review_store=review_store,
            markup_service=markup,
            **_eligibility_context(),
        )


def test_temporal_track_apply_rejects_stale_run_before_projection(tmp_path):
    store = _stored_track_run(tmp_path)
    store.mark_stale("run_tracker", "source_changed")
    markup = TemporalMarkupService(tmp_path / "project.json")

    with pytest.raises(
        TemporalTrackApplyPreflightError,
        match="stale",
    ) as error:
        prepare_temporal_track_apply(
            run_id="run_tracker",
            query_service=store.query_service(),
            markup_service=markup,
            track_id="track_1",
            label="Object",
            **_eligibility_context(),
        )
    assert error.value.issue_code == "temporal_tracking_run_stale"


def test_temporal_track_apply_revalidates_run_before_canonical_mutation(tmp_path):
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(tmp_path / "project.json")
    plan = prepare_temporal_track_apply(
        run_id="run_tracker",
        query_service=store.query_service(),
        markup_service=markup,
        track_id="track_1",
        label="Object",
        **_eligibility_context(),
    )
    store.mark_stale("run_tracker", "project_switched")

    with pytest.raises(TemporalTrackApplyPreflightError, match="stale"):
        apply_temporal_track_plan(
            plan,
            markup,
            query_service=store.query_service(),
            **_eligibility_context(),
        )


def test_temporal_track_apply_rejects_foreign_project_revision(tmp_path):
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(tmp_path / "project.json")
    context = _eligibility_context()
    context["current_project_binding"] = TemporalProjectBinding(
        "project-a",
        1,
    )

    with pytest.raises(TemporalTrackApplyPreflightError, match="another project"):
        prepare_temporal_track_apply(
            run_id="run_tracker",
            query_service=store.query_service(),
            markup_service=markup,
            track_id="track_1",
            label="Object",
            **context,
        )


def test_temporal_track_apply_rejects_changed_capture_asset_revision(tmp_path):
    store = _stored_track_run(tmp_path)
    query = store.query_service()
    ref = query.query_run_observations("run_tracker")[0].source_frame_ref
    markup = TemporalMarkupService(tmp_path / "project.json")
    context = _eligibility_context()
    context["current_revisions"] = {
        ref.asset_id: "changed-revision",
    }

    with pytest.raises(TemporalTrackApplyPreflightError, match="freshness"):
        prepare_temporal_track_apply(
            run_id="run_tracker",
            query_service=query,
            markup_service=markup,
            track_id="track_1",
            label="Object",
            **context,
        )


def test_temporal_track_apply_rejects_uncommitted_run(tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    writer = store.create_writer(
        run_id="run_uncommitted",
        processor_id="screph.opencv.tracker_mil.v1",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=1,
    )
    writer.start()
    markup = TemporalMarkupService(tmp_path / "project.json")

    with pytest.raises(TemporalTrackApplyPreflightError, match="status"):
        prepare_temporal_track_apply(
            run_id="run_uncommitted",
            query_service=store.query_service(),
            markup_service=markup,
            track_id="track_1",
            label="Object",
        )
    writer.close()


def test_temporal_apply_eligibility_is_typed_and_timeline_bound(tmp_path):
    store = _stored_track_run(tmp_path)
    query = store.query_service()

    ready = evaluate_temporal_track_apply_eligibility(
        run_id="run_tracker",
        query_service=query,
        **_eligibility_context(),
    )
    assert ready.status is TemporalTrackApplyEligibilityStatus.READY
    assert ready.eligible is True
    assert ready.terminal_committed is True
    assert ready.coverage_complete is True
    assert ready.requested_count == ready.visited_count == 2

    unavailable = evaluate_temporal_track_apply_eligibility(
        run_id="run_tracker",
        query_service=query,
        current_project_binding=None,
        current_timeline_id=None,
        current_timeline_revision=None,
        current_revisions=None,
    )
    assert (
        unavailable.status
        is TemporalTrackApplyEligibilityStatus.UNAVAILABLE
    )
    assert unavailable.issue_codes == (
        "temporal_tracking_project_context_unavailable",
    )

    context = _eligibility_context()
    context["current_timeline_revision"] = _TEST_TIMELINE_REVISION + 1
    stale = evaluate_temporal_track_apply_eligibility(
        run_id="run_tracker",
        query_service=query,
        **context,
    )
    assert stale.status is TemporalTrackApplyEligibilityStatus.STALE
    assert stale.eligible is False
    assert stale.issue_codes == (
        "temporal_tracking_timeline_revision_mismatch",
    )


def test_temporal_apply_rejects_terminal_record_without_valid_commit(tmp_path):
    store = _stored_track_run(tmp_path)
    commit_path = next(
        (store.root / "runs").glob("*/commit.json")
    )
    commit = json.loads(commit_path.read_text(encoding="utf-8"))
    commit["chunk_count"] += 1
    commit_path.write_text(
        json.dumps(commit, ensure_ascii=False),
        encoding="utf-8",
    )

    report = evaluate_temporal_track_apply_eligibility(
        run_id="run_tracker",
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    assert report.status is TemporalTrackApplyEligibilityStatus.UNAVAILABLE
    assert report.eligible is False
    assert report.terminal_committed is False
    assert report.issue_codes == (
        "temporal_tracking_terminal_commit_invalid",
    )


def test_temporal_apply_rejects_incompatible_persisted_output_schema(tmp_path):
    store = _stored_track_run(tmp_path)
    provenance_path = next(
        (store.root / "runs").glob("*/provenance.json")
    )
    provenance = json.loads(
        provenance_path.read_text(encoding="utf-8")
    )
    provenance["output_schemas"][0]["coordinate_space"] = (
        "plausible_other_space"
    )
    provenance_path.write_text(
        json.dumps(provenance, ensure_ascii=False),
        encoding="utf-8",
    )

    report = evaluate_temporal_track_apply_eligibility(
        run_id="run_tracker",
        query_service=store.query_service(),
        **_eligibility_context(),
    )

    assert report.status is TemporalTrackApplyEligibilityStatus.FAILED
    assert report.eligible is False
    assert report.issue_codes == (
        "temporal_tracking_output_schema_invalid",
    )


def test_partial_run_is_never_review_or_apply_complete(tmp_path):
    store = _stored_partial_track_run(tmp_path)
    query = store.query_service()
    default = evaluate_temporal_track_apply_eligibility(
        run_id="run_partial_tracker",
        query_service=query,
        **_eligibility_context(),
    )
    assert default.status is TemporalTrackApplyEligibilityStatus.PARTIAL
    assert default.eligible is False
    assert default.issue_codes == (
        "temporal_tracking_run_incomplete",
    )

    with pytest.raises(TemporalTrackApplyPreflightError) as error:
        build_temporal_track_candidate_set(
            run_id="run_partial_tracker",
            query_service=query,
            **_eligibility_context(),
        )
    assert error.value.issue_code == "temporal_tracking_run_incomplete"

def test_sequence_tracking_preview_preserves_partial_eligibility_status(
    tmp_path,
):
    store = _stored_partial_track_run(tmp_path)
    adapter = SequenceTrackingReviewAdapter(
        query_service=store.query_service(),
        review_owner=ModeMarkupStore.at(
            tmp_path / "partial-status-review",
            session_id="tracking-review",
            type_catalog_id="temporal_tracking",
        ),
        markup_service=lambda: TemporalMarkupService(
            tmp_path / "project.json"
        ),
        project_binding=lambda: TemporalProjectBinding(
            _TEST_PROJECT_REF,
            _TEST_PROJECT_GENERATION,
        ),
        current_revisions=lambda _context: dict(
            _TEST_SOURCE_REVISIONS
        ),
    )
    context = SequenceContext(
        project_ref=_TEST_PROJECT_REF,
        project_revision=_TEST_PROJECT_GENERATION,
        timeline_id=_TEST_TIMELINE_ID,
        timeline_revision=_TEST_TIMELINE_REVISION,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 0),
    )

    preview = adapter.preview_batch(
        context,
        "run_partial_tracker",
    )

    assert preview.status is SequencePresentationStatus.PARTIAL
    assert preview.issue_codes == (
        "temporal_tracking_run_incomplete",
    )


@pytest.mark.parametrize(
    ("payload_update", "issue_code"),
    (
        (
            lambda payload: payload.pop(
                "bbox_coordinate_contract",
                None,
            ),
            "temporal_tracking_coordinate_contract_invalid",
        ),
        (
            lambda payload: payload.update(
                {"bbox": [95, 2, 10, 12]}
            ),
            "temporal_tracking_bbox_out_of_bounds",
        ),
        (
            lambda payload: payload.update(
                {"coordinate_space": "plausible_other_space"}
            ),
            "temporal_tracking_observation_schema_invalid",
        ),
    ),
)
def test_temporal_apply_rejects_ambiguous_geometry(
    tmp_path,
    payload_update,
    issue_code,
):
    store = _stored_track_run(tmp_path)
    chunk_path = next(
        (store.root / "runs").glob(
            "*/chunks/observations_000000.jsonl"
        )
    )
    rows = [
        json.loads(line)
        for line in chunk_path.read_text(encoding="utf-8").splitlines()
    ]
    payload_update(rows[0]["payload"])
    chunk_path.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )

    with pytest.raises(TemporalTrackApplyPreflightError) as error:
        prepare_temporal_track_apply(
            run_id="run_tracker",
            query_service=store.query_service(),
            markup_service=TemporalMarkupService(
                tmp_path / "project.json"
            ),
            track_id="track_1",
            label="Object",
            **_eligibility_context(),
        )
    assert error.value.issue_code == issue_code


def test_temporal_markup_bound_to_project_history_round_trips(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    markup = TemporalMarkupService(project)
    history = ProjectUndoService(project_generation=1)
    markup.bind_project_history(history)
    track = TemporalTrack(
        "track_1",
        "Object",
        (
            TemporalTrackObservation(
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                (1.0, 2.0, 10.0, 12.0),
                "tracked",
                1.0,
                True,
            ),
        ),
    )

    markup.apply_track(track, expected_revision=0)
    assert history.stack.count() == 1
    assert len(markup.snapshot().tracks) == 1
    command = history.stack.command(0)
    assert command.metadata.estimated_bytes > 0
    assert command.observation_count == 1
    assert history.undo().ok
    assert markup.snapshot().tracks == ()
    assert history.redo().ok
    assert len(markup.snapshot().tracks) == 1


def test_temporal_markup_project_owner_reuses_only_active_project_generation(
    tmp_path,
):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    owner = TemporalMarkupProjectOwner()
    history_1 = ProjectUndoService(project_generation=1)

    first = owner.resolve(
        project,
        project_generation=1,
        project_history=history_1,
    )
    assert owner.resolve(
        project,
        project_generation=1,
        project_history=history_1,
    ) is first

    with pytest.raises(
        TemporalMarkupProjectScopeError,
        match="generations do not match",
    ):
        owner.resolve(
            project,
            project_generation=2,
            project_history=history_1,
        )

    history_2 = ProjectUndoService(project_generation=2)
    second = owner.resolve(
        project,
        project_generation=2,
        project_history=history_2,
    )
    assert second is not first
    owner.clear()
    assert owner.resolve(
        project,
        project_generation=2,
        project_history=history_2,
    ) is not second


def test_temporal_markup_project_owner_serializes_same_revision_writers(
    tmp_path,
):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    service = TemporalMarkupProjectOwner().resolve(
        project,
        project_generation=1,
    )
    start = Barrier(2)

    def apply(track_id: str) -> str:
        track = TemporalTrack(
            track_id,
            "Object",
            (
                TemporalTrackObservation(
                    SourceFrameRef(
                        "asset",
                        "revision",
                        source_frame_ordinal=0,
                    ),
                    (1.0, 2.0, 10.0, 12.0),
                ),
            ),
        )
        start.wait()
        try:
            service.apply_track(track, expected_revision=0)
        except TemporalMarkupRevisionConflict:
            return "conflict"
        return "applied"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(
            executor.map(apply, ("track_1", "track_2"))
        )

    assert sorted(outcomes) == ["applied", "conflict"]
    assert service.snapshot().revision == 1
    assert len(service.snapshot().tracks) == 1


def test_temporal_track_apply_rejects_stale_preview_revision(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker",
        query_service=store.query_service(),
        markup_service=markup,
        track_id="track_1",
        label="Object",
        **_eligibility_context(),
    )
    markup.apply_track(plan.track, expected_revision=0)

    with pytest.raises(RuntimeError, match="revision conflict"):
        apply_temporal_track_plan(
            plan,
            markup,
            query_service=store.query_service(),
            **_eligibility_context(),
        )


def test_manual_keyframes_replace_observation_and_interpolate(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker",
        query_service=store.query_service(),
        markup_service=markup,
        track_id="track_1",
        label="Object",
        **_eligibility_context(),
    )
    first = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    asset = first.tracks[0].observations[0].source_frame_ref
    end_ref = SourceFrameRef(asset.asset_id, asset.asset_revision_id, source_frame_ordinal=10)
    updated = markup.upsert_keyframe(
        "track_1",
        TemporalTrackObservation(end_ref, (11, 12, 20, 22), "tracked", 1.0),
        expected_revision=first.revision,
    )
    start_ref = SourceFrameRef(asset.asset_id, asset.asset_revision_id, source_frame_ordinal=0)
    updated = markup.upsert_keyframe(
        "track_1",
        TemporalTrackObservation(start_ref, (1, 2, 10, 12), "tracked", 1.0),
        expected_revision=updated.revision,
    )
    middle_ref = SourceFrameRef(asset.asset_id, asset.asset_revision_id, source_frame_ordinal=5)

    assert updated.tracks[0].interpolated_bbox(middle_ref) == (6.0, 7.0, 15.0, 17.0)
    assert updated.tracks[0].observations[0].source == "manual"
    assert updated.tracks[0].observations[0].protected is True


def test_lost_or_outside_observation_blocks_interpolated_bbox():
    asset_id = "asset"
    revision_id = "revision"
    start = SourceFrameRef(asset_id, revision_id, source_frame_ordinal=0)
    middle = SourceFrameRef(asset_id, revision_id, source_frame_ordinal=5)
    end = SourceFrameRef(asset_id, revision_id, source_frame_ordinal=10)
    track = TemporalTrack(
        "track_1",
        "Object",
        (
            TemporalTrackObservation(start, (1, 2, 10, 12), "tracked", 1.0),
            TemporalTrackObservation(middle, None, "lost", 0.0),
            TemporalTrackObservation(end, (11, 12, 20, 22), "tracked", 1.0),
        ),
    )

    assert track.interpolated_bbox(middle) is None


def test_temporal_observation_rejects_non_finite_geometry_and_confidence():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)

    with pytest.raises(ValueError, match="finite"):
        TemporalTrackObservation(ref, (float("nan"), 1.0, 10.0, 10.0))
    with pytest.raises(ValueError, match="finite"):
        TemporalTrackObservation(ref, (1.0, 1.0, 10.0, 10.0), confidence=float("inf"))


def test_temporal_identity_lineage_is_validated_on_reload():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)

    with pytest.raises(ValueError, match="lineage"):
        TemporalTrack(
            "track_1",
            "Object",
            (TemporalTrackObservation(ref, (1, 2, 10, 12)),),
            metadata={
                "identity_lineage": {
                    "schema_version": "temporal-identity-lineage.v1",
                    "operation": "merge",
                    "source_track_ids": [],
                    "target_track_ids": ["track_1"],
                    "canonical_revision": 1,
                    "reason_code": "identity_edit",
                }
            },
        )


def test_temporal_track_edit_commands_are_revision_checked(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    second_ref = snapshot.tracks[0].observations[1].source_frame_ref
    snapshot = markup.set_observation_state(
        "track_1", second_ref, "occluded", expected_revision=snapshot.revision
    )
    assert snapshot.tracks[0].observations[1].state == "occluded"
    assert snapshot.tracks[0].observations[1].protected is True

    snapshot = markup.split_track(
        "track_1", 1, "track_2", expected_revision=snapshot.revision
    )
    assert [track.track_id for track in snapshot.tracks] == ["track_1", "track_2"]
    assert snapshot.tracks[0].identity_lineage is not None
    assert snapshot.tracks[0].identity_lineage.operation == "split"
    assert snapshot.tracks[0].identity_lineage.canonical_revision == (
        snapshot.revision
    )
    assert snapshot.tracks[1].identity_lineage.role == "right"
    with pytest.raises(RuntimeError, match="revision conflict"):
        markup.trim_track("track_1", first_ordinal=0, expected_revision=1)


def test_remove_manual_keyframe_and_trim_track(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    first_ref = snapshot.tracks[0].observations[0].source_frame_ref
    snapshot = markup.remove_keyframe(
        "track_1", first_ref, expected_revision=snapshot.revision
    )
    assert len(snapshot.tracks[0].observations) == 1
    snapshot = markup.trim_track(
        "track_1", first_ordinal=1, expected_revision=snapshot.revision
    )
    assert snapshot.tracks[0].observations[0].source_frame_ref.source_frame_ordinal == 1


def test_rerun_apply_preserves_protected_manual_observation(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    ref = snapshot.tracks[0].observations[1].source_frame_ref
    snapshot = markup.upsert_keyframe(
        "track_1", TemporalTrackObservation(ref, (99, 98, 20, 21)),
        expected_revision=snapshot.revision,
    )

    rerun_plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    updated = apply_temporal_track_plan(
        rerun_plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    manual = next(item for item in updated.tracks[0].observations if item.source_frame_ref == ref)

    assert rerun_plan.preview["protected_manual_count"] == 1
    assert manual.bbox == (99, 98, 20, 21)
    assert manual.source == "manual"
    assert manual.protected is True


def test_temporal_markup_undo_redo_is_persisted_and_revision_checked(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    history = ProjectUndoService(project_generation=1)
    markup.bind_project_history(history)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    applied = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    ref = applied.tracks[0].observations[1].source_frame_ref
    edited = markup.set_observation_state(
        "track_1", ref, "occluded", expected_revision=applied.revision
    )

    persisted = json.loads(markup.path.read_text(encoding="utf-8"))
    assert persisted["schema_version"] == 2
    assert "history" not in persisted
    assert "redo" not in persisted

    assert history.undo().ok
    undone = TemporalMarkupService(project).snapshot()
    assert history.redo().ok
    redone = TemporalMarkupService(project).snapshot()

    assert undone.tracks[0].observations[1].state == "tracked"
    assert redone.tracks[0].observations[1].state == "occluded"
    assert redone.revision == edited.revision + 2


def test_temporal_identity_merge_and_reassign_are_atomic(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    snapshot = markup.split_track(
        "track_1", 1, "track_2", expected_revision=snapshot.revision
    )
    snapshot = markup.merge_tracks(
        "track_1", "track_2", expected_revision=snapshot.revision
    )
    assert len(snapshot.tracks) == 1
    assert len(snapshot.tracks[0].observations) == 2
    assert snapshot.tracks[0].metadata["merged_identity_ids"] == ["track_2"]
    assert snapshot.tracks[0].identity_lineage is not None
    assert snapshot.tracks[0].identity_lineage.operation == "merge"
    assert snapshot.tracks[0].identity_lineage.source_track_ids == (
        "track_1",
        "track_2",
    )

    renamed = markup.reassign_track_id(
        "track_1", "vehicle_7", expected_revision=snapshot.revision
    )
    assert renamed.tracks[0].track_id == "vehicle_7"
    assert renamed.tracks[0].metadata["identity_reassigned_from"] == "track_1"
    assert renamed.tracks[0].identity_lineage is not None
    assert renamed.tracks[0].identity_lineage.operation == "reassign"
    assert renamed.tracks[0].identity_lineage.target_track_ids == ("vehicle_7",)
    reloaded = TemporalMarkupService(project).snapshot()
    assert reloaded.tracks[0].identity_lineage == (
        renamed.tracks[0].identity_lineage
    )


def test_temporal_identity_merge_rejects_ambiguous_overlap(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    store = _stored_track_run(tmp_path)
    markup = TemporalMarkupService(project)
    plan = prepare_temporal_track_apply(
        run_id="run_tracker", query_service=store.query_service(), markup_service=markup,
        track_id="track_1", label="Object",
        **_eligibility_context(),
    )
    snapshot = apply_temporal_track_plan(
        plan,
        markup,
        query_service=store.query_service(),
        **_eligibility_context(),
    )
    duplicate = snapshot.tracks[0]
    from screen_selector.selector.domain.temporal_markup import TemporalTrack
    conflicting = TemporalTrack(
        "track_2", "Object",
        (
            TemporalTrackObservation(
                duplicate.observations[0].source_frame_ref,
                (90.0, 90.0, 20.0, 20.0),
            ),
        ),
    )
    snapshot = markup.apply_track(conflicting, expected_revision=snapshot.revision)

    with pytest.raises(ValueError, match="overlapping observations"):
        markup.merge_tracks(
            "track_1", "track_2", expected_revision=snapshot.revision
        )
