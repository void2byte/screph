from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceEntityPage,
    SequenceEntityRow,
    SequenceObservationProjection,
    SequencePresentationStatus,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceSampleProjection,
    SequenceScope,
    SequenceTrackRow,
    SequenceTrackStateSpan,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.tracking import (
    TemporalTrackCandidateRef,
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
    TemporalTrackingReviewQueryAdapter,
    TrackQualityProjectionService,
    TrackingCandidateQueryService,
)
from screen_selector.cv.mode_markup_store import ModeMarkupStore
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.temporal_tracking_review import (
    SelectorTemporalTrackingReviewPort,
    preserve_temporal_tracking_review,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.profile_projection import (
    GENERAL_TRACKING_PROFILE_ID,
)
from tests.test_selector_cv_metadata_persistence import (
    _DummyCanvasController,
)


def _context() -> SequenceContext:
    return SequenceContext(
        project_ref="project-a",
        project_revision=2,
        timeline_id="timeline-a",
        timeline_revision=4,
        source_frame_count=6,
        scope=SequenceScope(0, 5, 2),
        context_revision=1,
    )


def _detail(*, stale: bool = False) -> SequenceRunDetail:
    return SequenceRunDetail(
        run_id="tracking-run",
        processor_id="tracker",
        project_ref="project-a",
        timeline_id="timeline-a",
        timeline_revision=4,
        input_snapshot_hash="input-hash",
        config_hash="config-hash",
        recipe_hash="recipe-hash",
        execution_scope="offline_range",
        parameter_revision=1,
        implementation_id="implementation.tracker",
        runtime_id="python",
        status="completed",
        stale=stale,
    )


def _track() -> SequenceTrackRow:
    return SequenceTrackRow(
        track_id="track-1",
        output_kind="track_observation",
        first_sequence=0,
        last_sequence=5,
        observation_count=6,
        tracked_count=5,
        lost_count=1,
        keyframe_count=1,
        last_state="tracked",
        confidence_count=6,
        mean_confidence=0.8,
        minimum_confidence=0.5,
        maximum_confidence=0.95,
        state_spans=(
            SequenceTrackStateSpan(
                state="tracked",
                first_sequence=0,
                last_sequence=1,
                start_frame=0,
                end_frame=1,
                observation_count=2,
            ),
            SequenceTrackStateSpan(
                state="lost",
                first_sequence=2,
                last_sequence=3,
                start_frame=2,
                end_frame=3,
                observation_count=2,
            ),
            SequenceTrackStateSpan(
                state="empty",
                first_sequence=4,
                last_sequence=4,
                start_frame=4,
                end_frame=4,
                observation_count=1,
            ),
            SequenceTrackStateSpan(
                state="tracked",
                first_sequence=5,
                last_sequence=5,
                start_frame=5,
                end_frame=5,
                observation_count=1,
            ),
        ),
    )


class _Query:
    def __init__(self, *, stale: bool = False, next_cursor: str = "") -> None:
        self.detail = _detail(stale=stale)
        self.track_calls = 0
        self.next_cursor = next_cursor

    def get_context_run_detail(self, _context, _run_id):
        return self.detail

    def get_context_track_inventory(self, _context, _run_id):
        self.track_calls += 1
        return (_track(),)

    def get_context_entity_page(
        self,
        _context,
        _run_id,
        *,
        cursor="",
        limit=100,
    ):
        assert cursor == ""
        assert 0 < limit <= 256
        return SequenceEntityPage(
            items=(
                SequenceEntityRow(
                    entity_id="track-1",
                    output_kind="track_observation",
                    first_sequence=0,
                    last_sequence=5,
                    observation_count=6,
                    tracked_count=5,
                    lost_count=1,
                    empty_count=0,
                    keyframe_count=1,
                    last_state="tracked",
                    entity_type="person",
                ),
            ),
            next_cursor=self.next_cursor,
            total_count=2 if self.next_cursor else 1,
        )


class _TwoTrackQuery(_Query):
    def get_context_track_inventory(self, context, run_id):
        first = super().get_context_track_inventory(context, run_id)[0]
        return (
            first,
            replace(
                first,
                track_id="track-2",
                lost_count=0,
            ),
        )

    def get_context_entity_page(
        self,
        context,
        run_id,
        *,
        cursor="",
        limit=100,
    ):
        page = super().get_context_entity_page(
            context,
            run_id,
            cursor=cursor,
            limit=limit,
        )
        first = page.items[0]
        return SequenceEntityPage(
            items=(
                first,
                replace(first, entity_id="track-2"),
            ),
            next_cursor="",
            total_count=2,
        )


class _MaskQuery(_Query):
    def __init__(self) -> None:
        super().__init__()
        self.mask_preview_calls = []

    def get_context_track_inventory(self, context, run_id):
        track = super().get_context_track_inventory(context, run_id)[0]
        return (
            replace(
                track,
                track_id="mask-1",
                output_kind="track_mask_observation",
            ),
        )

    def get_context_entity_page(
        self,
        context,
        run_id,
        *,
        cursor="",
        limit=100,
    ):
        page = super().get_context_entity_page(
            context,
            run_id,
            cursor=cursor,
            limit=limit,
        )
        return SequenceEntityPage(
            items=(
                replace(
                    page.items[0],
                    entity_id="mask-1",
                    output_kind="track_mask_observation",
                ),
            ),
            total_count=1,
        )

    def get_context_track_mask_preview(
        self,
        context,
        run_id,
        track_id,
        *,
        max_preview_bytes,
        max_preview_dimension,
    ):
        self.mask_preview_calls.append(
            (
                context,
                run_id,
                track_id,
                max_preview_bytes,
                max_preview_dimension,
            )
        )
        return SimpleNamespace(
            run_id=run_id,
            track_id=track_id,
            artifact_hash="sha256:" + "a" * 64,
            coverage_ratio=0.5,
            width=32,
            height=24,
            mask_byte_count=96,
            thumbnail_bytes=b"thumbnail",
            thumbnail_media_type="image/png",
            issue_codes=(),
        )


class _OverlapEvidenceQuery:
    def __init__(self, *, second_unit: str = "px") -> None:
        self.second_unit = second_unit
        self.calls = []

    def query_context_observation_window(
        self,
        context,
        run_id,
        *,
        start_frame,
        end_frame,
        output_kind="",
    ):
        self.calls.append(
            (
                context,
                run_id,
                start_frame,
                end_frame,
                output_kind,
            )
        )
        samples = []
        for frame in (1, 2):
            observations = []
            for track_id, bbox, unit in (
                ("track-1", (0.0, 0.0, 10.0, 10.0), "px"),
                (
                    "track-2",
                    (5.0, 0.0, 10.0, 10.0),
                    self.second_unit,
                ),
            ):
                observations.append(
                    SequenceObservationProjection(
                        observation_ref=f"{run_id}:{frame}:{track_id}",
                        source_frame_ref=SourceFrameRef(
                            "asset-a",
                            "revision-a",
                            source_frame_ordinal=frame,
                        ),
                        sequence_number=frame,
                        output_kind="track_observation",
                        empty=False,
                        payload_preview="{}",
                        entity_ref=track_id,
                        state="tracked",
                        spatial_geometry={
                            "kind": "bbox_xywh",
                            "coordinate_space": "canvas_image",
                            "bbox": bbox,
                            "contract": {
                                "space": "canvas_image",
                                "units": unit,
                                "origin": "top_left",
                                "image_size_px": {
                                    "width": 100,
                                    "height": 100,
                                },
                            },
                        },
                    )
                )
            samples.append(
                SequenceSampleProjection(
                    timeline_frame_index=frame,
                    sequence_number=frame,
                    observations=tuple(observations),
                )
            )
        return tuple(samples)


class _TemporalOverlapQuery:
    def __init__(self) -> None:
        self.calls = []
        self.schema = TemporalOutputSchema(
            output_kind="track_observation",
            schema_version="test.track_observation.bbox.v1",
            alignment=TemporalOutputAlignment.FRAME,
            presentation_kinds=(TemporalPresentationKind.TABLE,),
            preferred_presentation=TemporalPresentationKind.TABLE,
            coordinate_space="source_image_px",
            clock_domain="timeline_frame",
            fields=(
                TemporalOutputField(
                    "track_id",
                    "Track",
                    TemporalValueKind.TEXT,
                    role="entity_id",
                ),
                TemporalOutputField(
                    "state",
                    "State",
                    TemporalValueKind.TEXT,
                    role="state",
                ),
                TemporalOutputField(
                    "confidence",
                    "Confidence",
                    TemporalValueKind.FLOAT,
                    unit="ratio",
                    role="confidence",
                ),
            ),
        )

    def get_run_input_snapshot(self, _run_id):
        return {
            "project_ref": "project-a",
            "timeline_id": "timeline-a",
            "timeline_revision": 4,
        }

    def get_run(self, _run_id):
        return SimpleNamespace(stale=False)

    def get_run_provenance(self, _run_id):
        return {"output_schemas": [self.schema.to_dict()]}

    def project_to_timeline(
        self,
        run_id,
        *,
        timeline_id,
        timeline_revision,
        start_frame,
        end_frame,
        max_points=None,
        require_indexed=False,
    ):
        self.calls.append(
            (
                run_id,
                timeline_id,
                timeline_revision,
                start_frame,
                end_frame,
                max_points,
                require_indexed,
            )
        )
        samples = []
        for frame in range(start_frame, end_frame + 1):
            observations = []
            for track_id, bbox in (
                ("track-1", (0.0, 0.0, 10.0, 10.0)),
                ("track-2", (5.0, 0.0, 10.0, 10.0)),
            ):
                observations.append(
                    SimpleNamespace(
                        sequence_number=frame,
                        source_frame_ref=SourceFrameRef(
                            "asset-a",
                            "revision-a",
                            source_frame_ordinal=frame,
                        ),
                        output_kind="track_observation",
                        empty=False,
                        payload={
                            "schema_version": self.schema.schema_version,
                            "coordinate_space": "source_image_px",
                            "clock_domain": "timeline_frame",
                            "units": {"confidence": "ratio"},
                            "track_id": track_id,
                            "state": "tracked",
                            "confidence": 0.9,
                            "bbox": bbox,
                            "bbox_coordinate_contract": {
                                "space": "source_image_px",
                                "units": "px",
                                "origin": "top_left",
                                "image_size_px": {
                                    "width": 100,
                                    "height": 100,
                                },
                            },
                        },
                    )
                )
            samples.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=frame,
                    observations=tuple(observations),
                    issue_codes=(),
                )
            )
        return tuple(samples)


def test_tracking_candidate_projection_joins_existing_typed_catalog():
    projection = TrackingCandidateQueryService(_Query()).project(
        _context(),
        "tracking-run",
    )

    assert projection.status is SequencePresentationStatus.READY
    assert len(projection.rows) == 1
    row = projection.rows[0]
    assert row.candidate_id == "track-1"
    assert row.entity_type == "person"
    assert row.semantic_type_available is True
    assert row.review_status == "unavailable"
    assert row.canonical_status == "unavailable"
    assert row.exploratory is True
    assert projection.review_available is False
    assert projection.canonical_apply_available is False


def test_mask_tracking_projection_is_lazy_and_never_reviewable():
    query = _MaskQuery()
    service = TrackingCandidateQueryService(query)

    projection = service.project(_context(), "tracking-run")

    assert query.mask_preview_calls == []
    assert projection.review_available is False
    assert projection.canonical_apply_available is False
    row = projection.rows[0]
    assert row.track.output_kind == "track_mask_observation"
    assert row.review_status == "unavailable"
    assert "read-only" in row.review_blocker

    preview = service.load_mask_preview(
        _context(),
        "tracking-run",
        "mask-1",
    )
    assert preview.coverage_ratio == 0.5
    assert query.mask_preview_calls[0][3:] == (256 * 1024, 256)


def test_tracking_candidate_projection_reads_plan38e_review_owner(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "review",
        session_id="tracking-review",
        type_catalog_id="temporal_tracking",
    )
    candidate = TemporalTrackCandidateRef(
        candidate_id="track-1",
        run_id="tracking-run",
        track_id="track-1",
        output_kind="track_observation",
        first_sequence=0,
        last_sequence=5,
        observation_count=6,
        label="Person",
    )
    package = TemporalTrackCandidateSet(
        source_id="tracking-run",
        run_id="tracking-run",
        input_snapshot_hash="input-hash",
        candidates=(candidate,),
    )
    store.persist_temporal_track_candidates(package)
    store.append_temporal_track_review_decision(
        TemporalTrackReviewDecision(
            decision_id="review-1",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision="accepted",
            reviewer="operator",
        )
    )

    projection = TrackingCandidateQueryService(
        _Query(),
        review_query=TemporalTrackingReviewQueryAdapter(store),
    ).project(_context(), "tracking-run")

    assert projection.status is SequencePresentationStatus.READY
    assert projection.review_available is True
    assert projection.rows[0].review_status == "accepted"
    assert projection.rows[0].canonical_status == "unavailable"


def test_selector_tracking_review_port_is_project_scoped(tmp_path):
    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    project_a.mkdir()
    project_b.mkdir()
    data_manager = type(
        "DataManager",
        (),
        {
            "current_project_dir": str(project_a),
            "current_artifact_root_rel": "project_artifacts",
            "current_project_id": "project-a",
        },
    )()
    port = SelectorTemporalTrackingReviewPort(data_manager)
    candidate = TemporalTrackCandidateRef(
        candidate_id="track-1",
        run_id="tracking-run",
        track_id="track-1",
        output_kind="track_observation",
        first_sequence=0,
        last_sequence=5,
        observation_count=6,
    )
    package = TemporalTrackCandidateSet(
        source_id="tracking-run",
        run_id="tracking-run",
        input_snapshot_hash="input-hash",
        candidates=(candidate,),
    )
    port.persist_temporal_track_candidates(package)
    assert (
        port.read_temporal_track_candidates(
            source_id="tracking-run",
        ).candidate_set_digest
        == package.candidate_set_digest
    )

    data_manager.current_project_dir = str(project_b)
    data_manager.current_project_id = "project-b"

    try:
        port.read_temporal_track_candidates(source_id="tracking-run")
    except ValueError as exc:
        assert "unknown source_id" in str(exc)
    else:
        raise AssertionError("Review port leaked candidates across projects.")


def test_tracking_review_owner_preservation_copies_validated_state(tmp_path):
    source_root = tmp_path / "source_artifacts"
    source_store = ModeMarkupStore.at(
        source_root / "review" / "temporal_tracking",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    candidate = TemporalTrackCandidateRef(
        candidate_id="track-1",
        run_id="tracking-run",
        track_id="track-1",
        output_kind="track_observation",
        first_sequence=0,
        last_sequence=5,
        observation_count=6,
    )
    package = TemporalTrackCandidateSet(
        source_id="tracking-run",
        run_id="tracking-run",
        input_snapshot_hash="input-hash",
        candidates=(candidate,),
    )
    decision = TemporalTrackReviewDecision(
        decision_id="review-1",
        source_id=package.source_id,
        candidate_set_digest=package.candidate_set_digest,
        candidate_id=candidate.candidate_id,
        candidate_digest=candidate.candidate_digest,
        decision="accepted",
        reviewer="operator",
    )
    source_store.persist_temporal_track_candidates(package)
    source_store.append_temporal_track_review_decision(decision)
    destination_store = ArtifactStore(tmp_path / "target_artifacts")

    preserved = preserve_temporal_tracking_review(
        source_project_dir=str(tmp_path),
        source_artifact_root_ref=source_root.name,
        project_id="project-a",
        destination_store=destination_store,
    )

    copied_store = ModeMarkupStore.at(
        destination_store.root_dir / "review" / "temporal_tracking",
        session_id="project-a",
        type_catalog_id="temporal_tracking",
    )
    assert preserved == ("tracking-run",)
    assert copied_store.read_temporal_track_candidates(
        source_id="tracking-run"
    ) == package
    assert copied_store.latest_temporal_track_review_by_candidate(
        source_id="tracking-run"
    ) == {"track-1": decision}


def test_tracking_review_owner_survives_save_resave_and_autosave(tmp_path):
    autosave_dir = tmp_path / "autosave"
    controller = _DummyCanvasController()
    manager = DataManager(
        controller,
        auto_save_base_dir=str(autosave_dir),
    )
    controller.data_manager = manager
    manager.current_project_dir = str(tmp_path)
    manager.current_artifact_root_rel = "source_artifacts"
    port = SelectorTemporalTrackingReviewPort(manager)
    candidate = TemporalTrackCandidateRef(
        candidate_id="track-1",
        run_id="tracking-run",
        track_id="track-1",
        output_kind="track_observation",
        first_sequence=0,
        last_sequence=5,
        observation_count=6,
    )
    package = TemporalTrackCandidateSet(
        source_id="tracking-run",
        run_id="tracking-run",
        input_snapshot_hash="input-hash",
        candidates=(candidate,),
    )
    decision = TemporalTrackReviewDecision(
        decision_id="review-1",
        source_id=package.source_id,
        candidate_set_digest=package.candidate_set_digest,
        candidate_id=candidate.candidate_id,
        candidate_digest=candidate.candidate_digest,
        decision="accepted",
        reviewer="operator",
    )
    port.persist_temporal_track_candidates(package)
    port.append_temporal_track_review_decision(decision)
    saved_path = tmp_path / "saved.json"

    assert manager.save_annotations(
        str(saved_path),
        project_name="Tracking review",
    )
    assert port.read_temporal_track_candidates(
        source_id="tracking-run"
    ) == package
    assert manager.save_annotations(
        str(saved_path),
        project_name="Tracking review",
    )
    assert port.latest_temporal_track_review_by_candidate(
        source_id="tracking-run"
    ) == {"track-1": decision}

    reopened_controller = _DummyCanvasController()
    reopened_manager = DataManager(reopened_controller)
    reopened_controller.data_manager = reopened_manager
    reopened_manager.load_annotations(str(saved_path))
    reopened_port = SelectorTemporalTrackingReviewPort(reopened_manager)
    assert reopened_port.read_temporal_track_candidates(
        source_id="tracking-run"
    ) == package
    assert reopened_port.latest_temporal_track_review_by_candidate(
        source_id="tracking-run"
    ) == {"track-1": decision}

    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    autosave_payload = json.loads(
        Path(autosave_path).read_text(encoding="utf-8")
    )
    autosave_port = SelectorTemporalTrackingReviewPort(
        SimpleNamespace(
            current_project_dir=str(Path(autosave_path).parent),
            current_artifact_root_rel=autosave_payload["artifact_root"],
            current_project_id=manager.current_project_id,
        )
    )
    assert autosave_port.read_temporal_track_candidates(
        source_id="tracking-run"
    ) == package


def test_tracking_candidate_projection_is_partial_without_complete_entity_page():
    projection = TrackingCandidateQueryService(
        _Query(next_cursor="entity-cursor"),
    ).project(_context(), "tracking-run", entity_limit=8)

    assert projection.status is SequencePresentationStatus.PARTIAL
    assert projection.entity_next_cursor == "entity-cursor"
    assert "tracking_candidate_entity_page_truncated" in projection.issue_codes
    assert projection.rows[0].entity_type == "person"


def test_stale_tracking_run_is_rejected_before_track_inventory_read():
    query = _Query(stale=True)
    projection = TrackingCandidateQueryService(query).project(
        _context(),
        "tracking-run",
    )

    assert projection.status is SequencePresentationStatus.STALE
    assert projection.rows == ()
    assert query.track_calls == 0


def test_tracking_quality_projects_only_exact_gap_and_lost_lifecycle_ranges():
    candidates = TrackingCandidateQueryService(_Query()).project(
        _context(),
        "tracking-run",
    )
    projection = TrackQualityProjectionService().project(candidates)

    assert projection.status is SequencePresentationStatus.PARTIAL
    assert len(projection.issues) == 2
    lost, gap = projection.issues
    assert lost.code == "track.lost_range"
    assert lost.track_ids == ("track-1",)
    assert (lost.first_sequence, lost.last_sequence) == (2, 3)
    assert (lost.start_frame, lost.end_frame) == (2, 3)
    assert gap.code == "track.gap"
    assert (gap.first_sequence, gap.last_sequence) == (4, 4)
    assert (gap.start_frame, gap.end_frame) == (4, 4)
    assert all(issue.severity == "unknown" for issue in projection.issues)
    assert all(
        issue.resolution_status == "unavailable"
        for issue in projection.issues
    )
    assert all(
        issue.evidence_kind == "track_inventory.lifecycle_span.v2"
        for issue in projection.issues
    )
    assert (
        "tracking_quality_severity_policy_unavailable"
        in projection.issue_codes
    )


def test_tracking_quality_projects_exact_bounded_bbox_overlap_evidence():
    candidates = TrackingCandidateQueryService(_TwoTrackQuery()).project(
        _context(),
        "tracking-run",
    )
    evidence_query = _OverlapEvidenceQuery()

    projection = TrackQualityProjectionService(
        evidence_query
    ).project(candidates, context=_context())

    overlap = next(
        issue
        for issue in projection.issues
        if issue.code == "track.identity_overlap"
    )
    assert evidence_query.calls == [
        (
            _context(),
            "tracking-run",
            0,
            5,
            "track_observation",
        )
    ]
    assert overlap.track_ids == ("track-1", "track-2")
    assert (overlap.first_sequence, overlap.last_sequence) == (1, 2)
    assert (overlap.start_frame, overlap.end_frame) == (1, 2)
    assert overlap.observation_count == 2
    assert overlap.evidence_kind == (
        "temporal_index.bounded_bbox_overlap.v1"
    )
    assert abs(overlap.evidence_value - (1.0 / 3.0)) < 1e-12
    assert overlap.evidence_unit == "ratio"
    assert overlap.coordinate_space == "canvas_image"
    assert overlap.severity == "unknown"
    assert overlap.resolution_status == "unavailable"
    assert projection.status is SequencePresentationStatus.PARTIAL


def test_tracking_quality_rejects_bbox_unit_mismatch_without_overlap_fallback():
    candidates = TrackingCandidateQueryService(_TwoTrackQuery()).project(
        _context(),
        "tracking-run",
    )

    projection = TrackQualityProjectionService(
        _OverlapEvidenceQuery(second_unit="normalized"),
    ).project(candidates, context=_context())

    assert not any(
        issue.code == "track.identity_overlap"
        for issue in projection.issues
    )
    assert "tracking_quality_spatial_units_mismatch" in (
        projection.issue_codes
    )
    assert projection.status is SequencePresentationStatus.PARTIAL


class _ViewModelQuery(_TwoTrackQuery):
    def list_context_runs(self, _context):
        return (
            (
                SequenceRunRow(
                    run_id="tracking-run",
                    processor_id="tracker",
                    status="completed",
                    requested_count=6,
                    visited_count=6,
                    issue_count=0,
                    stale=False,
                ),
            ),
            (),
        )


def test_sequence_view_model_consumes_tracking_candidate_projection():
    query = _ViewModelQuery()
    temporal_query = _TemporalOverlapQuery()
    model = SequenceWorkspaceViewModel(
        lambda: (
            type(
                "Descriptor",
                (),
                {
                    "provider_id": "tracker",
                    "display_name": "Tracker",
                    "output_kinds": ("track_observation",),
                    "available": True,
                    "unavailable_reason": "",
                    "requires_seed_bbox": False,
                    "method_id": "track_single_bbox",
                    "algorithm_id": "algorithm.tracker",
                    "implementation_id": "implementation.tracker",
                    "output_schemas": (),
                    "capability": SimpleNamespace(
                        to_dict=lambda: {
                            "method_id": "track_single_bbox",
                            "required_seed_kinds": [],
                            "supported_gap_policies": ["fail"],
                            "supported_directions": ["forward"],
                            "supported_scopes": ["offline_range"],
                            "output_schemas": [],
                            "ready": True,
                        }
                    ),
                },
            )(),
        ),
        query,
        tracking_candidate_adapter=TrackingCandidateQueryService(query),
        tracking_quality_adapter=TrackQualityProjectionService(
            SequenceResultQueryAdapter(temporal_query)
        ),
    )

    snapshot = model.refresh(_context())
    snapshot = model.select_profile(GENERAL_TRACKING_PROFILE_ID)

    assert snapshot.tracking_candidates is not None
    assert snapshot.tracking_candidates.status is SequencePresentationStatus.READY
    assert snapshot.tracking_quality is not None
    assert snapshot.tracking_quality.status is SequencePresentationStatus.PARTIAL
    overlap = next(
        issue
        for issue in snapshot.tracking_quality.issues
        if issue.code == "track.identity_overlap"
    )
    assert overlap.track_ids == ("track-1", "track-2")
    assert (overlap.start_frame, overlap.end_frame) == (0, 5)
    assert temporal_query.calls == [
        (
            "tracking-run",
            "timeline-a",
            4,
            0,
            5,
            None,
            True,
        )
    ]
    assert snapshot.tracks[0].track_id == "track-1"
