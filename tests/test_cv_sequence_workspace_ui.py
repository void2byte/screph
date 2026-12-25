from __future__ import annotations

import hashlib
import pytest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.cv.sequences.adapters.capture_source import (
    CaptureSequenceContextAdapter,
)
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    SequenceCVAuthoringAdapter,
)
from screen_selector.cv.sequences.adapters.experiment import (
    SequenceExperimentAdapter,
)
from screen_selector.cv.sequences.adapters.execution import (
    SequenceExecutionAdapter,
)
from screen_selector.cv.sequences.adapters.evidence_handoff import (
    SequenceEvidenceHandoffAdapter,
)
from screen_selector.cv.sequences.adapters.timeline import (
    SequenceTimelineAdapter,
)
from screen_selector.cv.sequences.adapters.tracking_review import (
    SequenceTrackingCommandUnavailable,
)
from screen_selector.cv.sequences.authoring_recipe import (
    build_sequence_authoring_state,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SequenceExperimentLibrary,
    SequenceExperimentLibrarySnapshot,
)
from screen_selector.cv.sequences.profile_projection import (
    GENERAL_TRACKING_PROFILE_ID,
)
from screen_selector.cv.sequences.contracts import (
    SequenceBooleanLane,
    SequenceBooleanPoint,
    SequenceEntityRow,
    SequenceObservationProjection,
    SequenceOutputChannelPage,
    SequenceOutputChannelRow,
    SequenceOutputColumn,
    SequenceOutputPresentation,
    SequenceOutputRow,
    SequenceOutputViewKind,
    SequencePlotPoint,
    SequencePlotSeries,
    SequencePose3DSample,
    SequencePresentationStatus,
    SequenceQualificationMetricObservation,
    SequenceQualificationRecordProjection,
    SequenceIssueRow,
    SequenceResultInventory,
    SequenceResultPresentation,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceSampleProjection,
    SequenceScope,
    SequenceTimelinePoint,
    SequenceTrackRow,
    SequenceTransform2DSample,
    SequenceTrajectoryPoint,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.temporal.export import (
    TemporalEvidenceHandoffReceipt,
)
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.tracking.candidates import (
    TrackingCandidateQueryService,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace


class _EmptyQuery:
    def list_context_runs(self, _context):
        return (), ()


class _IndexedTrackingQuery:
    def list_context_runs(self, _context):
        return (
            (
                SequenceRunRow(
                    run_id="tracking-run",
                    processor_id="tracker",
                    status="completed",
                    requested_count=8,
                    visited_count=8,
                    issue_count=0,
                    stale=False,
                ),
            ),
            (),
        )

    def get_context_run_detail(self, context, run_id):
        return SequenceRunDetail(
            run_id=run_id,
            processor_id="tracker",
            project_ref=context.project_ref,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash="input-hash",
            config_hash="config-hash",
            recipe_hash="recipe-hash",
            execution_scope="offline_range",
            parameter_revision=2,
            implementation_id="test.tracker",
            runtime_id="python",
        )

    def get_context_track_inventory(self, _context, _run_id):
        return (
            SequenceTrackRow(
                track_id="track-1",
                output_kind="track_observation",
                first_sequence=0,
                last_sequence=7,
                observation_count=8,
                tracked_count=7,
                lost_count=1,
                empty_count=1,
                keyframe_count=1,
                confidence_count=8,
                last_state="tracked",
                mean_confidence=0.8,
                minimum_confidence=0.6,
                maximum_confidence=0.9,
            ),
        )


class _RuntimeHandoffQuery(_IndexedTrackingQuery):
    def __init__(self) -> None:
        self.evidence_ref = object()
        self.calls = []

    def build_context_runtime_evidence_ref(self, context, run_id):
        self.calls.append((context, run_id))
        return self.evidence_ref

    def get_context_run_detail(self, context, run_id):
        return replace(
            super().get_context_run_detail(context, run_id),
            status="completed",
        )


class _MultiIndexedTrackingQuery(_IndexedTrackingQuery):
    def get_context_track_inventory(self, context, run_id):
        first = super().get_context_track_inventory(context, run_id)[0]
        return (
            first,
            replace(
                first,
                track_id="track-2",
                tracked_count=8,
                lost_count=0,
                empty_count=0,
            ),
        )


class _TrackingReviewStatuses:
    def get_review_statuses(self, _run_id, candidate_ids):
        return {candidate_id: "unreviewed" for candidate_id in candidate_ids}


class _AcceptedTrackingReviewStatuses:
    def get_review_statuses(self, _run_id, candidate_ids):
        return {candidate_id: "accepted" for candidate_id in candidate_ids}


class _TrackingReviewCommands:
    def __init__(self):
        self.decision_calls = []
        self.prepare_calls = []
        self.apply_calls = []
        self.plan = None
        self.preview_result = None
        self.apply_error = None
        self.identity_preview_calls = []
        self.identity_apply_calls = []

    def record_decision(
        self,
        context,
        run_id,
        candidate_ids,
        **kwargs,
    ):
        self.decision_calls.append((context, run_id, candidate_ids, kwargs))
        return SimpleNamespace(
            decisions=tuple(
                SimpleNamespace(candidate_id=candidate_id)
                for candidate_id in candidate_ids
            )
        )

    def prepare_batch(self, context, run_id):
        self.prepare_calls.append((context, run_id))
        preview = SimpleNamespace(
            create_count=2,
            update_count=0,
            unchanged_count=0,
            rejected_count=0,
            protected_manual_count=0,
            track_ids=("track-1", "track-2"),
        )
        self.plan = SimpleNamespace(selector_plan=SimpleNamespace(preview=preview))
        return self.plan

    def preview_batch(self, context, run_id):
        if self.preview_result is not None:
            return self.preview_result
        return SimpleNamespace(
            eligible=True,
            plan=self.prepare_batch(context, run_id),
            issue_codes=(),
            blocking_candidate_ids=(),
            missing_candidate_ids=(),
            deferred_candidate_ids=(),
            message="",
        )

    def apply_batch(self, context, plan):
        self.apply_calls.append((context, plan))
        if self.apply_error is not None:
            raise self.apply_error
        return SimpleNamespace(
            revision=3,
            track_ids=("track-1", "track-2"),
        )

    def preview_identity_reassign(
        self,
        context,
        run_id,
        candidate_id,
        target_track_id,
    ):
        self.identity_preview_calls.append(
            (
                "reassign",
                context,
                run_id,
                candidate_id,
                target_track_id,
            )
        )
        return SimpleNamespace(
            eligible=True,
            candidate_id=candidate_id,
            source_track_id=candidate_id,
            target_track_id=target_track_id,
            canonical_revision=3,
        )

    def apply_identity_reassign(self, context, preview):
        self.identity_apply_calls.append(("reassign", context, preview))
        return SimpleNamespace(revision=4)

    def preview_identity_merge(
        self,
        context,
        run_id,
        candidate_ids,
        *,
        overlap_policy,
    ):
        self.identity_preview_calls.append(
            (
                "merge",
                context,
                run_id,
                candidate_ids,
                overlap_policy,
            )
        )
        return SimpleNamespace(
            eligible=True,
            source_track_ids=candidate_ids,
            overlap_policy=overlap_policy,
            canonical_revision=4,
        )

    def apply_identity_merge(self, context, preview):
        self.identity_apply_calls.append(("merge", context, preview))
        return SimpleNamespace(revision=5)

    def preview_identity_split(
        self,
        context,
        run_id,
        candidate_id,
        split_ordinal,
        new_track_id,
    ):
        self.identity_preview_calls.append(
            (
                "split",
                context,
                run_id,
                candidate_id,
                split_ordinal,
                new_track_id,
            )
        )
        return SimpleNamespace(
            eligible=True,
            source_track_id=candidate_id,
            new_track_id=new_track_id,
            split_ordinal=split_ordinal,
            left_observation_count=split_ordinal,
            right_observation_count=8 - split_ordinal,
            canonical_revision=5,
        )

    def apply_identity_split(self, context, preview):
        self.identity_apply_calls.append(("split", context, preview))
        return SimpleNamespace(revision=6)


class _PresentationQuery:
    def __init__(
        self,
        view_kind: SequenceOutputViewKind = SequenceOutputViewKind.PLOT,
        *,
        pose_3d: bool = False,
    ):
        self.viewport_calls = []
        self.view_kind = view_kind
        self.pose_3d = bool(pose_3d)

    def list_context_runs(self, _context):
        return (
            (
                SequenceRunRow(
                    run_id="flow-run",
                    processor_id="flow",
                    status="completed",
                    requested_count=8,
                    visited_count=8,
                    issue_count=0,
                    stale=False,
                ),
            ),
            (),
        )

    def get_context_run_detail(self, context, run_id):
        return SequenceRunDetail(
            run_id=run_id,
            processor_id="flow",
            project_ref=context.project_ref,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash="input-hash",
            config_hash="config-hash",
            recipe_hash="recipe-hash",
            execution_scope="offline_range",
            parameter_revision=1,
        )

    def query_context_presentation(self, context, run_id, *, viewport=None):
        self.viewport_calls.append(viewport)
        viewport_start, viewport_end = viewport or (0, 7)
        is_trajectory = self.view_kind is SequenceOutputViewKind.TRAJECTORY
        is_pose = is_trajectory and self.pose_3d
        observation = SequenceObservationProjection(
            observation_ref=f"{run_id}:3:3:0",
            source_frame_ref=SourceFrameRef(
                "asset-a",
                "revision-a",
                source_frame_ordinal=3,
            ),
            sequence_number=3,
            output_kind="metric",
            empty=False,
            payload_preview='{"value":1.5}',
            entity_ref="metric-1",
            confidence=0.9,
        )
        columns = (
            SequenceOutputColumn(
                path="value",
                label="Value",
                value_kind="float",
                unit="px/frame",
            ),
        )
        rows = tuple(
            SequenceOutputRow(
                timeline_frame_index=frame,
                sequence_number=frame,
                values=(frame / 2.0,),
                selected=frame == 3,
            )
            for frame in (3,)
        )
        output_presentation = SequenceOutputPresentation(
            status=SequencePresentationStatus.READY,
            view_kind=self.view_kind,
            output_kind="metric",
            schema_version="test.metric.v1",
            alignment="frame" if is_trajectory else "pair",
            coordinate_space=(
                ("vo_origin_frame" if is_pose else "frame_px")
                if is_trajectory
                else "source_image_px"
            ),
            clock_domain="timeline_frame",
            input_kind="sample" if is_trajectory else "pair",
            input_start_frame=3 if is_trajectory else 2,
            input_end_frame=3,
            anchor_frame=3,
            columns=columns,
            rows=rows,
            series=(
                (
                    SequencePlotSeries(
                        path="value",
                        label="Value",
                        unit="px/frame",
                        points=tuple(
                            SequencePlotPoint(
                                timeline_frame_index=frame,
                                sequence_number=frame,
                                value=frame / 2.0,
                                selected=frame == 3,
                            )
                            for frame in (2, 3, 4)
                        ),
                    ),
                )
                if self.view_kind is SequenceOutputViewKind.PLOT
                else ()
            ),
            trajectory_points=(
                tuple(
                    SequenceTrajectoryPoint(
                        timeline_frame_index=frame,
                        sequence_number=frame,
                        x=(float(frame) if is_pose else float(frame * 2)),
                        y=(float(-2 * frame) if is_pose else float(frame)),
                        selected=frame == 3,
                    )
                    for frame in (2, 3, 4)
                )
                if is_trajectory
                else ()
            ),
            trajectory_kind=(
                "camera_pose_plan_view"
                if is_pose
                else "image_2d" if is_trajectory else ""
            ),
            calibration_required=is_pose,
            calibration_ref=("inline_calibration_sha256:test" if is_pose else ""),
            transform_2d_expected=is_trajectory and not is_pose,
            transform_2d=(
                SequenceTransform2DSample(
                    timeline_frame_index=3,
                    sequence_number=3,
                    transform_kind="image_2d",
                    model="similarity",
                    direction="source_to_target",
                    source_space="frame_px",
                    target_space="frame_px",
                    translation_unit="px",
                    rotation_unit="rad",
                    frame_convention=("origin_frame_to_current_frame"),
                    matrix=(
                        (1.0, 0.0, 6.0),
                        (0.0, 1.0, 3.0),
                        (0.0, 0.0, 1.0),
                    ),
                    valid=True,
                    source_frame_ordinal=0,
                    target_frame_ordinal=3,
                    overlap_ratio=0.9,
                    inlier_count=8,
                    sample_count=10,
                    residual=0.25,
                )
                if is_trajectory and not is_pose
                else None
            ),
            pose_3d_expected=is_pose,
            pose_3d=(
                SequencePose3DSample(
                    timeline_frame_index=3,
                    sequence_number=3,
                    pose_kind="camera_pose_se3",
                    direction="current_camera_to_origin_camera",
                    source_space="camera_frame",
                    target_space="vo_origin_frame",
                    translation_unit="unit_step",
                    rotation_unit="rad",
                    scale_status="unit_step_unscaled",
                    frame_convention=("current_camera_to_segment_origin_camera"),
                    calibration_ref=("inline_calibration_sha256:test"),
                    trajectory_x_axis="x",
                    trajectory_y_axis="z",
                    matrix=(
                        (1.0, 0.0, 0.0, 3.0),
                        (0.0, 1.0, 0.0, 0.0),
                        (0.0, 0.0, 1.0, -6.0),
                        (0.0, 0.0, 0.0, 1.0),
                    ),
                    valid=True,
                    source_frame_ordinal=3,
                    target_frame_ordinal=0,
                    inlier_count=8,
                    sample_count=10,
                    residual=0.25,
                )
                if is_pose
                else None
            ),
        )
        return SequenceResultPresentation(
            context_digest=context.digest,
            run_id=run_id,
            status=SequencePresentationStatus.READY,
            viewport_start=viewport_start,
            viewport_end=viewport_end,
            anchor_frame=3,
            active_samples=(
                SequenceSampleProjection(
                    timeline_frame_index=3,
                    sequence_number=3,
                    observations=(observation,),
                ),
            ),
            timeline_points=tuple(
                SequenceTimelinePoint(
                    timeline_frame_index=frame,
                    sequence_number=frame,
                    observation_count=1 if frame == 3 else 0,
                    output_kinds=("metric",) if frame == 3 else (),
                )
                for frame in (2, 3, 4)
            ),
            output_presentation=output_presentation,
            run_status="completed",
        )


class _MutablePresentationQuery(_PresentationQuery):
    def __init__(self):
        super().__init__()
        self.runs = [
            SequenceRunRow(
                run_id="flow-run",
                processor_id="flow",
                status="completed",
                requested_count=8,
                visited_count=8,
                issue_count=0,
                stale=False,
            )
        ]

    def list_context_runs(self, _context):
        return tuple(self.runs), ()


class _EventInventoryQuery(_PresentationQuery):
    def get_context_result_inventory(self, _context, run_id, *, limit=100):
        assert limit > 0
        return SequenceResultInventory(
            run_id=run_id,
            entities=(
                SequenceEntityRow(
                    entity_id="activity_1",
                    entity_type="activity",
                    output_kind="temporal_event",
                    first_sequence=1,
                    last_sequence=3,
                    start_frame=1,
                    end_frame=3,
                    observation_count=3,
                    tracked_count=0,
                    lost_count=0,
                    empty_count=0,
                    keyframe_count=0,
                    last_state="end",
                ),
            ),
            entity_total_count=1,
        )


class _IssueInventoryQuery(_PresentationQuery):
    def get_context_result_inventory(self, _context, run_id, *, limit=100):
        assert limit > 0
        return SequenceResultInventory(
            run_id=run_id,
            issues=(
                SequenceIssueRow(
                    code="low_confidence",
                    severity="warning",
                    occurrence_count=1,
                    first_sequence=2,
                    last_sequence=2,
                    unscoped_count=0,
                    message_preview="confidence below threshold",
                ),
            ),
            issue_total_count=1,
        )

    def query_context_presentation(self, context, run_id, **kwargs):
        presentation = super().query_context_presentation(
            context,
            run_id,
            **kwargs,
        )
        return replace(
            presentation,
            timeline_points=tuple(
                (
                    replace(point, issue_codes=("low_confidence",))
                    if point.sequence_number == 2
                    else point
                )
                for point in presentation.timeline_points
            ),
        )


class _CompareQuery:
    def validate_context_experiment_run(self, context, run_ref, *, selected_frame=None, output_kind=""):
        # Metadata-only UI double. Real dependency integrity is exercised by
        # test_cv_sequence_frame_experiment and test_cv_sequence_experiment_read_scope.
        assert selected_frame is None
        assert run_ref.run_id in {"baseline", "candidate"}
        assert output_kind == "metric"
        assert run_ref.input_snapshot_hash == self.get_context_run_detail(context, run_ref.run_id).input_snapshot_hash
        return None

    def __init__(self):
        self.presentation_calls = []
        self.schema = TemporalOutputSchema(
            output_kind="metric",
            schema_version="test.metric.v1",
            alignment=TemporalOutputAlignment.PAIR,
            presentation_kinds=(
                TemporalPresentationKind.TABLE,
                TemporalPresentationKind.PLOT,
            ),
            preferred_presentation=TemporalPresentationKind.PLOT,
            coordinate_space="source_image_px",
            clock_domain="timeline_frame",
            fields=(
                TemporalOutputField(
                    path="value",
                    label="Value",
                    value_kind=TemporalValueKind.FLOAT,
                    unit="px/frame",
                    plottable=True,
                ),
            ),
        )

    def list_context_runs(self, _context):
        return (
            (
                SequenceRunRow(
                    run_id="baseline",
                    processor_id="flow",
                    status="completed",
                    requested_count=8,
                    visited_count=8,
                    issue_count=0,
                    stale=False,
                ),
                SequenceRunRow(
                    run_id="candidate",
                    processor_id="flow",
                    status="completed",
                    requested_count=8,
                    visited_count=8,
                    issue_count=0,
                    stale=False,
                ),
            ),
            (),
        )

    def get_context_run_detail(self, context, run_id):
        return SequenceRunDetail(
            run_id=run_id,
            processor_id="flow",
            project_ref=context.project_ref,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash="input-hash",
            config_hash=f"config-{run_id}",
            recipe_hash=f"recipe-{run_id}",
            execution_scope="offline_range",
            parameter_revision=1,
            implementation_id=f"implementation.{run_id}",
            runtime_id="python",
            status="completed",
        )

    def get_context_output_channel_page(
        self,
        _context,
        run_id,
        *,
        cursor="",
        limit=100,
    ):
        del cursor, limit
        baseline = run_id == "baseline"
        return SequenceOutputChannelPage(
            items=(
                SequenceOutputChannelRow(
                    output_kind="metric",
                    first_sequence=0,
                    last_sequence=7,
                    observation_count=6 if baseline else 8,
                    empty_count=1 if baseline else 0,
                    entity_count=7 if baseline else 10,
                    confidence_count=6 if baseline else 8,
                    mean_confidence=0.7 if baseline else 0.8,
                ),
            ),
            next_cursor="",
            total_count=1,
        )

    def get_context_output_schemas(self, _context, _run_id):
        return (self.schema,)

    def query_context_presentation(
        self,
        context,
        run_id,
        *,
        max_points=200,
        viewport=None,
        selection=None,
    ):
        input_ref = selection.input_ref
        input_start = input_ref.reference.timeline_frame_index
        input_end = input_ref.target.timeline_frame_index
        anchor = input_ref.anchor.timeline_frame_index
        viewport_start, viewport_end = viewport or (
            max(0, anchor - 1),
            min(context.source_frame_count - 1, anchor + 1),
        )
        offset = 0.0 if run_id == "baseline" else 1.0
        self.presentation_calls.append((run_id, max_points, viewport, selection))
        output = SequenceOutputPresentation(
            status=SequencePresentationStatus.READY,
            view_kind=SequenceOutputViewKind.PLOT,
            output_kind="metric",
            schema_version=self.schema.schema_version,
            alignment=self.schema.alignment.value,
            coordinate_space=self.schema.coordinate_space,
            clock_domain=self.schema.clock_domain,
            input_kind="pair",
            input_start_frame=input_start,
            input_end_frame=input_end,
            anchor_frame=anchor,
            columns=(
                SequenceOutputColumn(
                    path="value",
                    label="Value",
                    value_kind="float",
                    unit="px/frame",
                ),
            ),
            rows=(
                SequenceOutputRow(
                    timeline_frame_index=anchor,
                    sequence_number=anchor,
                    values=(float(anchor) + offset,),
                    selected=True,
                ),
            ),
            series=(
                SequencePlotSeries(
                    path="value",
                    label="Value",
                    unit="px/frame",
                    points=tuple(
                        SequencePlotPoint(
                            timeline_frame_index=frame,
                            sequence_number=frame,
                            value=float(frame) + offset,
                            selected=frame == anchor,
                        )
                        for frame in range(
                            viewport_start,
                            viewport_end + 1,
                        )
                    ),
                ),
            ),
        )
        return SequenceResultPresentation(
            context_digest=context.digest,
            run_id=run_id,
            status=SequencePresentationStatus.READY,
            viewport_start=viewport_start,
            viewport_end=viewport_end,
            anchor_frame=anchor,
            output_presentation=output,
            run_status="completed",
        )


class _EvidenceQuery(_CompareQuery):
    def __init__(self):
        super().__init__()
        self.schema = TemporalOutputSchema(
            output_kind="metric",
            schema_version="test.metric.v1",
            alignment=TemporalOutputAlignment.PAIR,
            presentation_kinds=(
                TemporalPresentationKind.TABLE,
                TemporalPresentationKind.PLOT,
            ),
            preferred_presentation=TemporalPresentationKind.PLOT,
            coordinate_space="source_image_px",
            clock_domain="timeline_frame",
            fields=(
                TemporalOutputField(
                    path="value",
                    label="Value",
                    value_kind=TemporalValueKind.FLOAT,
                    unit="px/frame",
                    plottable=True,
                ),
            ),
        )

    def list_context_runs(self, _context):
        return (
            (
                SequenceRunRow(
                    run_id="evidence-run",
                    processor_id="flow",
                    status="completed",
                    requested_count=8,
                    visited_count=8,
                    issue_count=0,
                    stale=False,
                ),
            ),
            (),
        )

    def get_context_run_detail(self, context, run_id):
        return SequenceRunDetail(
            run_id=run_id,
            processor_id="flow",
            project_ref=context.project_ref,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash="1" * 64,
            config_hash="2" * 64,
            recipe_hash="3" * 64,
            execution_scope="offline_range",
            parameter_revision=1,
            implementation_id="implementation.evidence",
            runtime_id="runtime.evidence",
            status="completed",
        )

    def get_context_output_channel_page(
        self,
        _context,
        _run_id,
        *,
        cursor="",
        limit=100,
    ):
        del cursor, limit
        return SequenceOutputChannelPage(
            items=(
                SequenceOutputChannelRow(
                    output_kind="metric",
                    first_sequence=0,
                    last_sequence=7,
                    observation_count=8,
                    empty_count=0,
                    entity_count=0,
                    confidence_count=8,
                    mean_confidence=0.8,
                ),
            ),
            next_cursor="",
            total_count=1,
        )

    def get_context_output_schemas(self, _context, _run_id):
        return (self.schema,)


class _CapturingTemporalEvidenceExport:
    def __init__(self):
        self.calls = []

    def export_evidence_handoff(self, request, path):
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"typed evidence")
        raw = destination.read_bytes()
        self.calls.append((request, destination))
        return TemporalEvidenceHandoffReceipt(
            path=destination,
            file_sha256=hashlib.sha256(raw).hexdigest(),
            content_digest="a" * 64,
            byte_size=len(raw),
            run_id=request.run_id,
            output_kind=request.output_kind,
            selected_frame_count=(request.end_frame - request.start_frame + 1),
            observation_count=1,
        )


class _ExperimentPersistence:
    def __init__(self, *, qualification_record_ref=""):
        self.library = SequenceExperimentLibrary(project_id="project-ui")
        self.qualification_record_ref = qualification_record_ref

    def load(self, _context):
        return self._snapshot()

    def save(self, _context, manifest):
        if self.qualification_record_ref:
            manifest = replace(
                manifest,
                qualification_record_ref=self.qualification_record_ref,
                qualification_status="external_record_linked",
                experiment_id="",
            )
        self.library = self.library.with_manifest(manifest)
        return self._snapshot()

    def _snapshot(self):
        return SequenceExperimentLibrarySnapshot(
            status=(
                SequencePresentationStatus.READY
                if self.library.experiments
                else SequencePresentationStatus.EMPTY
            ),
            experiments=self.library.experiments,
            artifact_ref="experiments/sequence_experiments.v2.json",
            content_hash="0" * 64,
            message="test project artifact",
        )


class _ReadyQualificationProjection:
    def project(self, manifest):
        return SequenceQualificationRecordProjection(
            experiment_id=manifest.experiment_id,
            record_ref=manifest.qualification_record_ref,
            status=SequencePresentationStatus.READY,
            capability_key="cv.temporal.metric_pair",
            environment_profile_ref=(
                "environment.synthetic.preview_non_release_non_ci.v1"
            ),
            environment_qualification_ref=("cvpeq:sha256:" + "b" * 64),
            threshold_profile_ref=("threshold.synthetic.preview_non_release_non_ci.v1"),
            evaluation_state="complete",
            decision="pass",
            validity_state="current",
            metric_observations=(
                SequenceQualificationMetricObservation(
                    metric_ref="metric.motion.endpoint_error.v1",
                    dataset_slice_ref="dataset.synthetic.v1/pair",
                    threshold_ref="threshold.synthetic.preview_non_release_non_ci.v1",
                    value=0.2,
                    unit="px",
                    sample_count=20,
                    decision="pass",
                ),
            ),
            message="Qualification is current.",
        )


class _SharedTimelineHost(QObject):
    track_item_clicked = Signal(str, object)
    go_to_frame_requested = Signal(int)
    viewport_changed = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.plugin = None

    def register_timeline_plugin(self, plugin):
        self.plugin = plugin

    def unregister_timeline_plugin(self, plugin_id):
        if self.plugin is not None and self.plugin.plugin_id == plugin_id:
            self.plugin = None

    def refresh_timeline_tracks(self):
        return None

    def set_source_type(self, _value):
        return None

    def set_frame_count(self, _value):
        return None

    def set_visible_range(self, _start, _end):
        return None

    def set_current_frame(self, _value):
        return None

    def set_status_message(self, _value):
        return None

    def set_ready(self, _value):
        return None


def _descriptor(provider_id, method_id, display_name):
    source = next(
        item
        for item in build_default_temporal_provider_registry().descriptors()
        if bool(item.requires_seed_bbox)
        == (method_id == "track_single_bbox")
    )
    return SimpleNamespace(
        provider_id=provider_id,
        display_name=display_name,
        output_kinds=("metric",),
        available=True,
        unavailable_reason="",
        requires_seed_bbox=method_id == "track_single_bbox",
        method_id=method_id,
        algorithm_id=provider_id,
        implementation_id=provider_id,
        params=(),
        sequence_default_execution_supported=False,
        sequence_default_execution_issue_codes=(),
        capability=replace(source.capability, method_id=method_id),
    )


def _workspace(
    qtbot,
    *,
    run_query=None,
    deferred_presentation=False,
    descriptors=None,
    experiment_adapter=None,
    experiment_persistence=None,
    qualification_adapter=None,
    execution_adapter=None,
    evidence_handoff=None,
    tracking_candidate_adapter=None,
    tracking_quality_adapter=None,
    tracking_review_adapter=None,
):
    source = CaptureSequenceContextAdapter(
        project_ref=lambda: "project-a",
        project_revision=lambda: 1,
        timeline_state=lambda: {
            "frame_count": 8,
            "source_generation": 0,
            "current_frame": 3,
            "timeline_id": "timeline-a",
            "timeline_revision": 2,
        },
        frame_count=lambda: 8,
        current_frame=lambda: 3,
        freeze_range=lambda start, end: TemporalInputSnapshot(
            "snapshot-a",
            tuple(
                TemporalInputEntry(
                    sequence,
                    SourceFrameRef(
                        "asset-a",
                        "revision-a",
                        source_frame_ordinal=frame,
                    ),
                )
                for sequence, frame in enumerate(range(start, end + 1))
            ),
            "timeline-a",
            2,
        ),
    )
    provider_descriptors = tuple(
        descriptors
        or (
            _descriptor("flow", "estimate_optical_flow", "Optical Flow"),
            _descriptor("tracker", "track_single_bbox", "Object Tracker"),
        )
    )
    model = SequenceWorkspaceViewModel(
        lambda: provider_descriptors,
        run_query or _EmptyQuery(),
        defer_presentation_queries=deferred_presentation,
        experiment_adapter=experiment_adapter,
        experiment_persistence=experiment_persistence,
        qualification_adapter=qualification_adapter,
        evidence_handoff=evidence_handoff,
        tracking_candidate_adapter=tracking_candidate_adapter,
        tracking_quality_adapter=tracking_quality_adapter,
    )
    activated = []
    authoring = SequenceCVAuthoringAdapter(source, activated.append)
    widget = SequenceWorkspace(
        context_adapter=source,
        view_model=model,
        authoring_adapter=authoring,
        execution_adapter=execution_adapter,
        tracking_review_adapter=tracking_review_adapter,
    )
    qtbot.addWidget(widget)
    widget.refresh_from_host()
    return widget, activated


def _readiness_text(widget: SequenceWorkspace) -> str:
    return "\n".join(item.text for item in widget.readiness_checklist.items)


def test_workspace_exposes_shared_profiles_and_tracking_contribution(qtbot):
    widget, _activated = _workspace(qtbot)

    assert widget.timeline_presentation_host.objectName() == (
        "sequence_timeline_presentation_host"
    )
    assert widget.timeline_presentation_host.layout() is not None
    assert widget.timeline_presentation_host.toolTip()
    assert widget.timeline_scroll.widget() is widget.timeline_presentation_host
    assert (
        widget.timeline_scroll.verticalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOn
    )
    assert widget.profile_box.count() == 2
    assert widget.method_list.count() == 2
    assert widget.snapshot.context.scope == SequenceScope(0, 7, 3)
    # Without a timeline selection the range is the whole timeline; frames
    # are numbered from 1 as in the timeline's frame field.
    assert "весь таймлайн, кадры 1–8 из 8" in widget.scope_label.text()
    assert "опорный кадр 4" in widget.scope_label.text()
    assert not widget.presentation_tabs.isTabVisible(widget._tracking_tab_index)
    assert "пара 2" in widget.active_input_label.text()
    assert "3" in widget.active_input_label.text()

    widget.follow_playhead(6)
    qtbot.waitUntil(
        lambda: widget.snapshot.context.scope.anchor_frame == 6,
        timeout=1000,
    )
    assert widget.snapshot.context.scope.start_frame == 0
    assert widget.snapshot.context.scope.end_frame == 7

    tracking_index = widget.profile_box.findData(GENERAL_TRACKING_PROFILE_ID)
    widget.profile_box.setCurrentIndex(tracking_index)

    assert widget.presentation_tabs.isTabVisible(widget._tracking_tab_index)
    assert widget.method_list.count() == 1
    assert "Object Tracker" in widget.method_list.item(0).text()
    assert widget.track_table.columnCount() == 5


def test_selected_temporal_run_hands_exact_owner_ref_to_runtime(
    qtbot,
    monkeypatch,
):
    query = _RuntimeHandoffQuery()
    widget, _activated = _workspace(qtbot, run_query=query)
    main_window = QMainWindow()
    qtbot.addWidget(main_window)
    main_window.setCentralWidget(widget)
    opened = []

    from screen_selector.cv.result_store import runtime_launcher

    monkeypatch.setattr(
        runtime_launcher,
        "open_temporal_result_run_inspection",
        lambda **kwargs: opened.append(kwargs) or object(),
    )

    assert widget.snapshot.selected_run_id == "tracking-run"
    assert widget.open_runtime_button.isEnabled()
    widget.open_runtime_button.click()

    assert len(query.calls) == 1
    assert query.calls[0][1] == "tracking-run"
    assert opened == [
        {
            "evidence_ref": query.evidence_ref,
            "main_window": main_window,
            "parent": widget,
        }
    ]
    assert "Запуск и проверка" in widget.status_label.text()


def test_timeline_range_replaces_separate_sequence_range_controls(qtbot):
    widget, _activated = _workspace(qtbot)

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        snapshot = widget.select_timeline_range(2, 5, 3)

    assert signal.args == [3]
    assert snapshot.context.scope == SequenceScope(2, 5, 3)
    assert "интервал таймлайна, кадры 3–6" in widget.scope_label.text()
    assert not widget.scope_follows_source
    assert not hasattr(widget, "range_widget")

    snapshot = widget.clear_timeline_range()

    assert snapshot.context.scope == SequenceScope(0, 7, 3)


def test_whole_timeline_range_follows_frames_appended_later(qtbot):
    """Without a committed interval the range is the whole source, not its old frame numbers."""
    widget, _activated = _workspace(qtbot)
    state = {"frame_count": 8, "source_generation": 0, "current_frame": 3,
             "timeline_id": "timeline-a", "timeline_revision": 2}
    adapter = widget._context_adapter
    adapter._timeline_state = lambda: dict(state)
    adapter._frame_count = lambda: state["frame_count"]
    widget.clear_timeline_range()
    assert widget.snapshot.context.scope == SequenceScope(0, 7, 3)
    assert widget.scope_follows_source

    state.update(frame_count=12, timeline_revision=3)
    widget.refresh_from_host()
    assert widget.snapshot.context.scope == SequenceScope(0, 11, 3)
    assert "весь таймлайн, кадры 1–12 из 12" in widget.scope_label.text()

    # A committed interval keeps its frames when the source grows.
    widget.select_timeline_range(2, 5, 3)
    state.update(frame_count=16, timeline_revision=4)
    widget.refresh_from_host()
    assert widget.snapshot.context.scope == SequenceScope(2, 5, 3)
    assert "интервал таймлайна, кадры 3–6 из 16" in widget.scope_label.text()


def _range_authoring_workspace(qtbot):
    from tests.test_cv_sequence_inline_controls import _AuthoringHost

    class Host(_AuthoringHost):
        def accept_sequence_authoring_handoff(self, handoff):
            self.accepted.append(handoff)
            self._state = build_sequence_authoring_state(
                handoff.request, handoff.input_snapshot, authoring_revision=len(self.accepted),
                parameter_revision=4, params={"levels": 5}, capability_plan={"ready": True},
                execution_scope="offline_range", gap_policy="reset", direction="forward", stride=1,
                processing_scale=1.0, pre_roll_frames=0, post_roll_frames=0, live_drop_policy="reject")
            self.sequence_authoring_state_changed.emit(self._state)

    widget, _activated = _workspace(qtbot)
    host = Host()
    qtbot.addWidget(host)
    widget.inline_settings._authoring_host = host
    authoring = widget._authoring_adapter
    authoring._activate_cv_panel = widget.inline_settings.show_for_handoff
    host.sequence_authoring_state_changed.connect(authoring.accept_authoring_state)
    host.sequence_authoring_state_changed.connect(widget.accept_authoring_state)
    widget.select_method("flow")
    return widget, host


def test_range_receipt_settles_exact_authoring_before_queued_callback(qtbot):
    from PySide6.QtCore import QTimer

    widget, host = _range_authoring_workspace(qtbot)
    authoring = widget._authoring_adapter
    original = authoring.current_authoring_state
    scope = SequenceScope(2, 5, 3)

    snapshot = widget.select_timeline_range(scope.start_frame, scope.end_frame, scope.anchor_frame)

    settled = authoring.current_authoring_state
    assert len(host.accepted) == 2
    assert host.accepted[-1].request.scope == scope
    assert settled.context_digest == snapshot.context.digest
    assert settled.provider_id == "flow"
    assert settled.recipe_digest != original.recipe_digest
    assert settled.parameter_revision == original.parameter_revision
    assert not widget._pending_inline_provider_id
    assert not widget._pending_inline_context_digest
    # A later callback cannot repeat the authoring request or change its digest.
    drained = []
    QTimer.singleShot(0, widget, lambda: drained.append(True))
    qtbot.waitUntil(lambda: bool(drained))
    assert len(host.accepted) == 2
    assert authoring.current_authoring_state is settled
    assert not host.accepted[-1].input_snapshot.entries[0].source_frame_ref == (
        host.accepted[0].input_snapshot.entries[0].source_frame_ref)


@pytest.mark.parametrize("change", ["provider", "context"])
def test_range_handoff_refuses_change_during_playhead_signal(qtbot, change):
    widget, host = _range_authoring_workspace(qtbot)

    def change_owner(_anchor):
        if change == "provider":
            widget._snapshot = widget._view_model.select_provider("tracker")
            widget._schedule_inline_settings_open("tracker")
        else:
            widget._scope_override = SequenceScope(1, 6, 3)
            widget.command_snapshot()

    widget.playhead_requested.connect(change_owner)
    with pytest.raises(RuntimeError, match="range authoring context changed"):
        widget.select_timeline_range(2, 5, 3)
    assert len(host.accepted) == 1
    if change == "provider":
        assert widget._pending_inline_provider_id == "tracker"
        assert widget._pending_inline_context_digest == widget.snapshot.context.digest


@pytest.mark.parametrize("change", ["provider", "context"])
def test_queued_inline_handoff_rejects_changed_provider_or_context(qtbot, change):
    widget, activated = _workspace(qtbot)
    widget._schedule_inline_settings_open("flow")
    if change == "provider":
        widget._snapshot = widget._view_model.select_provider("tracker")
    else:
        # A committed interval (not the whole timeline) changes the context.
        widget._scope_override = SequenceScope(2, 5, 3)
        widget._scope_follows_source = False
        widget.command_snapshot()
    assert widget._open_pending_inline_settings() is None
    assert not activated
    assert not widget._pending_inline_provider_id
    assert not widget._pending_inline_context_digest


def test_timeline_block_scrolls_tall_mounted_presentation(qtbot):
    widget, _activated = _workspace(qtbot)

    class _NaturalHeightTimeline(QWidget):
        def sizeHint(self):
            return QSize(800, 500)

    mounted_timeline = _NaturalHeightTimeline(widget.timeline_presentation_host)
    widget.timeline_presentation_host.layout().addWidget(mounted_timeline)
    widget.resize(1200, 720)
    widget.show()

    qtbot.waitUntil(
        lambda: (
            widget.timeline_presentation_host.minimumHeight() >= 500
            and widget.timeline_scroll.verticalScrollBar().maximum() > 0
        ),
        timeout=1000,
    )


def test_workspace_vertical_splitter_handles_have_movable_ranges(qtbot):
    widget, _activated = _workspace(qtbot)
    widget.inline_settings.setVisible(True)
    widget.resize(1200, 720)
    widget.show()
    QApplication.processEvents()

    splitter = widget.workspace_splitter
    for handle_index in range(1, splitter.count()):
        minimum, maximum = splitter.getRange(handle_index)
        assert maximum > minimum, (handle_index, splitter.sizes())
        before = splitter.sizes()
        current = sum(before[:handle_index]) + (
            splitter.handleWidth() * (handle_index - 1)
        )
        target = maximum if current < (minimum + maximum) // 2 else minimum
        splitter.moveSplitter(target, handle_index)
        QApplication.processEvents()
        assert splitter.sizes() != before


def test_workspace_preserves_natural_height_and_enables_vertical_scroll(qtbot):
    widget, _activated = _workspace(qtbot)
    widget.resize(1200, 720)
    widget.show()

    qtbot.waitUntil(
        lambda: widget.content_scroll.verticalScrollBar().maximum() > 0,
        timeout=1000,
    )

    content = widget.content_scroll.widget()
    assert content is not None
    assert content.height() >= content.layout().sizeHint().height()
    assert content.height() > widget.content_scroll.viewport().height()
    timeline_height, configuration_height, inline_height, results_height = (
        widget.workspace_splitter.sizes()
    )
    assert timeline_height >= 260
    assert configuration_height >= 220
    assert inline_height == 0
    assert results_height >= 420


def test_workspace_exposes_tooltips_for_primary_sequence_controls(qtbot):
    widget, _activated = _workspace(qtbot)

    controls = (
        widget.scope_label,
        widget.refresh_button,
        widget.profile_box,
        widget.method_list,
        widget.run_table,
        widget.typed_output_table,
        widget.typed_output_plot,
        widget.typed_output_trajectory,
        widget.result_viewport_table,
        widget.result_observation_table,
        widget.run_button,
        widget.cancel_run_button,
        widget.canvas_dual_view_check,
        widget.track_table,
    )

    assert all(control.toolTip().strip() for control in controls)
    assert all(
        widget.presentation_tabs.tabToolTip(index).strip()
        for index in range(widget.presentation_tabs.count())
    )


def test_primary_execution_actions_follow_settings_before_results(qtbot):
    widget, _activated = _workspace(qtbot)
    widget.resize(1600, 900)
    widget.show()
    QApplication.processEvents()

    scroll_content = widget.content_scroll.widget()

    assert scroll_content is not None
    assert scroll_content.isAncestorOf(widget.timeline_presentation_host)
    assert scroll_content.isAncestorOf(widget.action_frame)
    # Run commands and the status line are pinned above the scrolled
    # workspace, so revealing a result never scrolls them away.
    assert widget.layout().indexOf(widget.run_bar) == 0
    assert widget.layout().indexOf(widget.content_scroll) == 1
    assert widget.layout().indexOf(widget.action_frame) == -1
    content_layout = scroll_content.layout()
    assert content_layout.indexOf(widget.workspace_splitter) == 0
    assert widget.workspace_splitter.orientation() == Qt.Orientation.Vertical
    assert widget.workspace_splitter.widget(0) is widget.timeline_scroll
    assert widget.workspace_splitter.widget(1) is widget.configuration_splitter
    assert widget.workspace_splitter.widget(2) is widget.inline_settings
    assert widget.workspace_splitter.widget(3) is widget.results_frame
    assert widget.configuration_splitter.widget(0) is widget.method_frame
    assert widget.configuration_splitter.widget(1) is widget.action_frame
    method_width, action_width = widget.configuration_splitter.sizes()
    assert action_width >= method_width * 3
    assert widget.results_splitter.orientation() == Qt.Orientation.Vertical
    assert widget.results_splitter.widget(0) is widget.run_frame
    assert widget.results_splitter.widget(1) is widget.results_content_splitter
    assert (
        widget.results_content_splitter.orientation()
        == Qt.Orientation.Horizontal
    )
    assert widget.results_content_splitter.widget(0) is widget.presentation_tabs
    assert isinstance(widget.method_columns, QVBoxLayout)
    assert not hasattr(widget, "configure_button")
    assert "Запустить операцию" in widget.run_button.text()
    assert widget.cancel_run_button.text() == "Отменить"
    run_bar = widget.run_bar.layout()
    assert run_bar.itemAt(0).widget() is widget.run_button
    assert run_bar.itemAt(1).widget() is widget.cancel_run_button
    assert run_bar.itemAt(2).widget() is widget.status_label
    action_bar = widget.action_frame.layout().itemAt(1).layout()
    assert action_bar.itemAt(0).widget() is widget.canvas_dual_view_check
    assert widget.readiness_checklist.items
    assert "Запуск недоступен" in _readiness_text(widget)


def test_canvas_dual_view_checkbox_controls_optional_pair_layout(qtbot):
    class _CanvasAdapter:
        supports_dual_view = True
        dual_view_enabled = False
        dual_view_error = ""

        def __init__(self):
            self.enabled_calls = []
            self.clear_calls = []

        def apply_snapshot(self, _snapshot):
            return SimpleNamespace(status="published", reason="")

        def set_dual_view_enabled(self, enabled, snapshot):
            self.dual_view_enabled = bool(enabled)
            self.enabled_calls.append((bool(enabled), snapshot.context.scope))
            return True

        def clear(self, **options):
            self.clear_calls.append(options)

    widget, _activated = _workspace(qtbot)
    adapter = _CanvasAdapter()
    widget.set_canvas_presentation_adapter(adapter)

    assert widget.canvas_dual_view_check.isEnabled()
    qtbot.mouseClick(
        widget.canvas_dual_view_check,
        Qt.MouseButton.LeftButton,
    )
    assert adapter.enabled_calls[-1] == (True, SequenceScope(0, 7, 3))

    widget.set_canvas_presentation_enabled(False)
    assert adapter.clear_calls[-1]["restore_layout"] is True


def test_inventory_scroll_requests_next_bounded_page(qtbot, monkeypatch):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(),
    )
    widget._snapshot = replace(
        widget.snapshot,
        result_inventory=SequenceResultInventory(
            run_id=widget.snapshot.selected_run_id,
            output_next_cursor="next-output-page",
        ),
    )
    calls = []
    monkeypatch.setattr(
        widget,
        "_load_more_inventory",
        lambda section: calls.append(section),
    )
    scrollbar = widget.output_inventory_table.verticalScrollBar()
    scrollbar.setRange(0, 1)

    widget._on_inventory_scrolled("outputs", widget.output_inventory_table, 1)

    assert calls == ["outputs"]


def test_unavailable_output_shows_schema_diagnostic(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(SequenceOutputViewKind.PLOT),
    )
    output = widget.snapshot.presentation.output_presentation
    assert output is not None
    unavailable = replace(
        output,
        status=SequencePresentationStatus.UNAVAILABLE,
        series=(),
        issue_codes=("coordinate_space_mismatch",),
        message="source_px != canvas_px",
    )

    widget._render_output_presentation(unavailable)

    assert not widget.output_diagnostic_button.isHidden()
    assert "нельзя полностью показать" in (widget.output_diagnostic_details.text())
    assert "coordinate_space_mismatch" in (widget.output_diagnostic_details.text())
    assert widget.typed_output_plot.isHidden()


def test_tracking_inventory_reviews_multi_selection_and_applies_one_batch(
    qtbot,
    monkeypatch,
):
    query = _MultiIndexedTrackingQuery()
    commands = _TrackingReviewCommands()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        tracking_candidate_adapter=TrackingCandidateQueryService(
            query,
            review_query=_TrackingReviewStatuses(),
        ),
        tracking_review_adapter=commands,
    )
    tracking_index = widget.profile_box.findData(GENERAL_TRACKING_PROFILE_ID)
    widget.profile_box.setCurrentIndex(tracking_index)
    assert widget.track_table.rowCount() == 2

    widget.track_table.blockSignals(True)
    try:
        widget.track_table.clearSelection()
        widget.track_table.setCurrentCell(1, 0)
        for row in (0, 1):
            for column in range(widget.track_table.columnCount()):
                widget.track_table.item(row, column).setSelected(True)
    finally:
        widget.track_table.blockSignals(False)
    widget._track_changed()

    assert widget._tracking_review_selection == ("track-1", "track-2")
    assert widget.snapshot.selection.entity_ref == "track-2"
    assert widget.tracking_accept_button.isEnabled()
    commands.preview_result = SimpleNamespace(
        eligible=False,
        plan=None,
        status=SequencePresentationStatus.UNAVAILABLE,
        issue_codes=("temporal_tracking_review_incomplete",),
        blocking_candidate_ids=("track-1", "track-2"),
        missing_candidate_ids=("track-1",),
        deferred_candidate_ids=("track-2",),
        message="Every candidate needs a terminal review decision.",
    )
    widget.tracking_apply_button.click()
    assert commands.apply_calls == []
    assert "temporal_tracking_review_incomplete" in (widget.status_label.text())
    assert "отсутствуют: track-1" in widget.status_label.text()
    assert "отложены: track-2" in widget.status_label.text()
    assert widget.snapshot.selection.entity_ref == "track-2"
    commands.preview_result = None
    widget.tracking_accept_button.click()
    assert commands.decision_calls[0][1:3] == (
        "tracking-run",
        ("track-1", "track-2"),
    )
    assert commands.decision_calls[0][3]["decision"] == "accepted"
    assert widget._tracking_review_selection == ("track-1", "track-2")

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    commands.apply_error = SequenceTrackingCommandUnavailable(
        "Temporal markup revision conflict.",
        issue_code="temporal_tracking_canonical_revision_changed",
        status=SequencePresentationStatus.STALE,
        blocking_candidate_ids=("track-1", "track-2"),
    )
    widget.tracking_apply_button.click()
    assert "temporal_tracking_canonical_revision_changed" in (
        widget.status_label.text()
    )
    assert widget.snapshot.selection.entity_ref == "track-2"
    commands.apply_error = None
    widget.tracking_apply_button.click()
    assert len(commands.prepare_calls) == 2
    assert len(commands.apply_calls) == 2
    assert commands.apply_calls[-1] == (
        widget.snapshot.context,
        commands.plan,
    )
    assert "версия 3" in widget.status_label.text()

    widget._prepare_tracking_batch()
    assert widget._tracking_batch_plan is commands.plan
    widget.invalidate_host_context()
    widget._refresh_timer.stop()
    assert widget._tracking_batch_plan is None
    assert not widget.tracking_apply_button.isEnabled()


def test_tracking_identity_commands_use_accepted_selection_and_unified_focus(
    qtbot,
    monkeypatch,
):
    query = _MultiIndexedTrackingQuery()
    commands = _TrackingReviewCommands()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        tracking_candidate_adapter=TrackingCandidateQueryService(
            query,
            review_query=_AcceptedTrackingReviewStatuses(),
        ),
        tracking_review_adapter=commands,
    )
    tracking_index = widget.profile_box.findData(GENERAL_TRACKING_PROFILE_ID)
    widget.profile_box.setCurrentIndex(tracking_index)
    assert widget.track_table.item(0, 4).text() == "принят"
    assert widget.track_table.item(1, 4).text() == "принят"
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    def select_rows(*rows, focus):
        widget.track_table.blockSignals(True)
        try:
            widget.track_table.clearSelection()
            widget.track_table.setCurrentCell(focus, 0)
            for row in rows:
                for column in range(widget.track_table.columnCount()):
                    widget.track_table.item(row, column).setSelected(True)
        finally:
            widget.track_table.blockSignals(False)
        widget._track_changed()

    select_rows(0, focus=0)
    assert widget.tracking_reassign_button.isEnabled()
    assert widget.tracking_split_button.isEnabled()
    assert not widget.tracking_merge_button.isEnabled()
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("vehicle-main", True),
    )
    widget.tracking_reassign_button.click()
    assert commands.identity_preview_calls[-1][0] == "reassign"
    assert commands.identity_preview_calls[-1][3:] == (
        "track-1",
        "vehicle-main",
    )

    select_rows(0, 1, focus=1)
    assert widget.snapshot.selection.entity_ref == "track-2"
    assert widget.tracking_merge_button.isEnabled()
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: (widget.tr("Предпочесть основной трек"), True),
    )
    widget.tracking_merge_button.click()
    assert commands.identity_preview_calls[-1][0] == "merge"
    assert commands.identity_preview_calls[-1][3] == (
        "track-2",
        "track-1",
    )
    assert commands.identity_preview_calls[-1][4] == "prefer_primary"

    select_rows(0, focus=0)
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("track-1-right", True),
    )
    monkeypatch.setattr(
        QInputDialog,
        "getInt",
        lambda *_args, **_kwargs: (4, True),
    )
    widget.tracking_split_button.click()
    assert commands.identity_preview_calls[-1][0] == "split"
    assert commands.identity_preview_calls[-1][3:] == (
        "track-1",
        4,
        "track-1-right",
    )
    assert tuple(item[0] for item in commands.identity_apply_calls) == (
        "reassign",
        "merge",
        "split",
    )
    assert "версия 6" in widget.status_label.text()


def test_pair_navigation_uses_typed_active_input_and_capture_playhead(qtbot):
    widget, _activated = _workspace(qtbot)

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        qtbot.mouseClick(
            widget.input_previous_button,
            Qt.MouseButton.LeftButton,
        )

    assert signal.args == [2]
    assert widget.snapshot.context.scope.anchor_frame == 2
    assert "пара 1" in widget.active_input_label.text()
    assert "2" in widget.active_input_label.text()


def test_window_navigation_uses_same_selection_and_playhead_seam(qtbot):
    descriptor = _descriptor(
        "flow",
        "bounded_window_metric",
        "Window metric",
    )
    descriptor.sequence_input_pattern = "sliding_window"
    descriptor.sequence_minimum_samples = 3
    descriptor.sequence_look_behind = 1
    descriptor.sequence_look_ahead = 1
    descriptor.sequence_anchor_role = "center"
    descriptor.sequence_boundary_policy = "require_complete"
    widget, _activated = _workspace(
        qtbot,
        descriptors=(descriptor,),
    )

    assert "окно 2–4" in widget.active_input_label.text()
    assert "окно · кадр 3" in widget.inspector_selection.text()

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        qtbot.mouseClick(
            widget.input_next_button,
            Qt.MouseButton.LeftButton,
        )

    assert signal.args == [4]
    assert widget.snapshot.context.scope.anchor_frame == 4
    assert "окно 3–5" in widget.active_input_label.text()
    assert "окно · кадр 4" in widget.inspector_selection.text()


def test_clicking_selected_method_opens_typed_settings(qtbot):
    widget, activated = _workspace(qtbot)

    with qtbot.waitSignal(widget.authoring_requested, timeout=1000) as signal:
        qtbot.mouseClick(
            widget.method_list.viewport(),
            Qt.MouseButton.LeftButton,
            pos=widget.method_list.visualItemRect(
                widget.method_list.currentItem()
            ).center(),
        )

    request = signal.args[0]
    assert request.provider_id == "flow"
    assert request.source_snapshot_ref == "snapshot-a"
    assert request.summary["frame_pair"] == (2, 3)
    assert len(activated) == 1
    assert activated[0].request == request

    state = build_sequence_authoring_state(
        request,
        activated[0].input_snapshot,
        authoring_revision=2,
        parameter_revision=6,
        params={"levels": 4},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=activated[0].input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )
    widget.accept_authoring_state(state)

    assert "настройки 2" in widget.method_list.currentItem().text()
    assert "Готов" in widget.method_list.currentItem().text()
    assert "параметры 6" in widget.inspector_authoring.text()
    assert state.recipe_digest in widget.inspector_authoring.text()


def test_selecting_another_method_opens_its_settings(qtbot):
    widget, activated = _workspace(qtbot)
    tracker_row = next(
        row
        for row in range(widget.method_list.count())
        if widget.method_list.item(row).data(Qt.ItemDataRole.UserRole) == "tracker"
    )

    with qtbot.waitSignal(widget.authoring_requested, timeout=1000) as signal:
        qtbot.mouseClick(
            widget.method_list.viewport(),
            Qt.MouseButton.LeftButton,
            pos=widget.method_list.visualItemRect(
                widget.method_list.item(tracker_row)
            ).center(),
        )

    assert signal.args[0].provider_id == "tracker"
    assert len(activated) == 1
    assert activated[0].request.provider_id == "tracker"
    assert "Нужна исходная рамка" in widget.method_list.currentItem().text()


def test_run_and_cancel_delegate_exact_authored_binding(qtbot):
    lifecycle = {"running": False, "owned": False, "cancelled": False}
    submitted = []

    def _submit(request):
        submitted.append(request)
        lifecycle["running"] = True
        lifecycle["owned"] = True
        return "run-sequence"

    def _cancel():
        lifecycle["cancelled"] = True
        lifecycle["running"] = False

    execution = SequenceExecutionAdapter(
        _submit,
        cancel=_cancel,
        is_running=lambda: lifecycle["running"],
        can_cancel_active=lambda: (lifecycle["running"] and lifecycle["owned"]),
        request_id_factory=lambda: "request-sequence-ui",
    )
    widget, activated = _workspace(
        qtbot,
        execution_adapter=execution,
    )
    widget.request_authoring()
    state = build_sequence_authoring_state(
        activated[0].request,
        activated[0].input_snapshot,
        authoring_revision=1,
        parameter_revision=4,
        params={"levels": 5},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=activated[0].input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )
    widget._authoring_adapter.accept_authoring_state(state)
    widget.accept_authoring_state(state)

    assert widget.run_button.isEnabled()
    assert "Готово к запуску" in _readiness_text(widget)
    qtbot.mouseClick(widget.run_button, Qt.MouseButton.LeftButton)

    assert len(submitted) == 1
    assert submitted[0].recipe_digest == state.recipe_digest
    assert submitted[0].source_snapshot_ref == "snapshot-a"
    assert submitted[0].params == {"levels": 5}
    assert widget.cancel_run_button.isEnabled()
    assert "Выполняется" in _readiness_text(widget)

    qtbot.mouseClick(
        widget.cancel_run_button,
        Qt.MouseButton.LeftButton,
    )

    assert lifecycle["cancelled"] is True
    assert widget.cancel_run_button.isEnabled() is False


def test_default_capable_method_is_ready_without_opening_settings(qtbot):
    descriptor = _descriptor(
        "flow",
        "estimate_optical_flow",
        "Optical Flow",
    )
    descriptor.sequence_default_execution_supported = True
    descriptor.params = (
        SimpleNamespace(name="levels", default=3),
        SimpleNamespace(name="window_size", default=15),
    )
    submitted = []
    execution = SequenceExecutionAdapter(
        lambda request: submitted.append(request) or "run-defaults",
        request_id_factory=lambda: "request-defaults-ui",
    )
    widget, activated = _workspace(
        qtbot,
        descriptors=(descriptor,),
        execution_adapter=execution,
    )

    assert activated == []
    assert "Готов" in widget.method_list.currentItem().text()
    assert widget.run_button.isEnabled()
    assert "параметры по умолчанию" in _readiness_text(widget)

    qtbot.mouseClick(widget.run_button, Qt.MouseButton.LeftButton)

    assert activated == []
    assert len(submitted) == 1
    assert submitted[0].params == {"levels": 3, "window_size": 15}
    assert submitted[0].recipe_digest
    assert submitted[0].capability_plan["configuration_source"] == (
        "temporal_provider_defaults"
    )


def test_completed_execution_selects_and_presents_its_new_result(qtbot):
    query = _MutablePresentationQuery()
    lifecycle = {"running": False}
    descriptor = _descriptor(
        "flow",
        "estimate_optical_flow",
        "Optical Flow",
    )
    descriptor.sequence_default_execution_supported = True

    def _submit(_request):
        query.runs.append(
            SequenceRunRow(
                run_id="new-flow-run",
                processor_id="flow",
                status="completed",
                requested_count=8,
                visited_count=8,
                issue_count=0,
                stale=False,
            )
        )
        lifecycle["running"] = True
        return "new-flow-run"

    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        deferred_presentation=True,
        descriptors=(descriptor,),
        execution_adapter=SequenceExecutionAdapter(
            _submit,
            is_running=lambda: lifecycle["running"],
        ),
    )
    assert widget.snapshot.selected_run_id == "flow-run"

    qtbot.mouseClick(widget.run_button, Qt.MouseButton.LeftButton)
    lifecycle["running"] = False
    widget._poll_execution_lifecycle()

    qtbot.waitUntil(
        lambda: (
            widget.snapshot.presentation is not None
            and widget.snapshot.presentation.run_id == "new-flow-run"
            and widget.snapshot.presentation.status
            is SequencePresentationStatus.READY
        ),
        timeout=3000,
    )

    assert widget.snapshot.selected_run_id == "new-flow-run"
    assert widget.snapshot.presentation is not None
    assert widget.snapshot.presentation.run_id == "new-flow-run"
    assert widget.run_table.currentRow() == 1
    assert widget.presentation_tabs.currentIndex() == 1
    # The status reports the outcome; the run ID stays in its tooltip.
    assert "new-flow-run" not in widget.status_label.text()
    assert "new-flow-run" in widget.status_label.toolTip()
    assert "Результат открыт ниже" in widget.status_label.text()


def test_fresh_authored_preflight_issue_is_not_reported_as_stale(qtbot):
    descriptor = _descriptor(
        "flow",
        "estimate_optical_flow",
        "Optical Flow",
    )
    descriptor.sequence_default_execution_supported = True
    widget, activated = _workspace(
        qtbot,
        descriptors=(descriptor,),
        execution_adapter=SequenceExecutionAdapter(lambda _request: "run"),
    )
    widget.request_authoring()
    handoff = activated[0]
    state = build_sequence_authoring_state(
        handoff.request,
        handoff.input_snapshot,
        authoring_revision=1,
        parameter_revision=1,
        params={"levels": -1},
        capability_plan={
            "ready": False,
            "issue_codes": ("sequence_provider_params_invalid",),
        },
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )

    widget._authoring_adapter.accept_authoring_state(state)
    widget.accept_authoring_state(state)

    assert widget.run_button.isEnabled() is False
    assert "параметры операции не прошли проверку" in _readiness_text(widget)
    assert "устарели" not in _readiness_text(widget)

    ready_state = build_sequence_authoring_state(
        handoff.request,
        handoff.input_snapshot,
        authoring_revision=2,
        parameter_revision=2,
        params={"levels": 4},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )

    widget._authoring_adapter.accept_authoring_state(ready_state)
    widget.accept_authoring_state(ready_state)

    assert widget.run_button.isEnabled()
    assert "подтверждённые настройки" in _readiness_text(widget)
    assert "устарели" not in _readiness_text(widget)


def test_odometry_requests_calibration_but_not_roi_setup(qtbot):
    descriptor = _descriptor(
        "odometry",
        "estimate_visual_odometry",
        "Visual odometry",
    )
    descriptor.sequence_input_pattern = "stateful_stream"
    descriptor.sequence_minimum_samples = 1
    descriptor.sequence_anchor_role = "sample"
    descriptor.sequence_boundary_policy = "require_complete"
    descriptor.sequence_default_execution_issue_codes = (
        "sequence_camera_calibration_required",
    )
    widget, _activated = _workspace(
        qtbot,
        descriptors=(descriptor,),
        execution_adapter=SequenceExecutionAdapter(lambda _request: "run"),
    )

    assert widget.run_button.isEnabled() is False
    assert "калибровка камеры" in _readiness_text(widget)
    assert "Нужна калибровка" in widget.method_list.currentItem().text()
    assert "калибров" in widget.method_list.currentItem().toolTip()


def test_tracking_profile_renders_only_indexed_track_inventory(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_IndexedTrackingQuery(),
    )

    tracking_index = widget.profile_box.findData(GENERAL_TRACKING_PROFILE_ID)
    widget.profile_box.setCurrentIndex(tracking_index)

    assert widget.track_table.rowCount() == 1
    assert widget.track_table.item(0, 0).text() == "track-1"
    assert widget.track_table.item(0, 2).text() == "8 · 0–7"
    assert widget.track_table.item(0, 3).text() == "1"
    assert widget.track_table.item(0, 4).text() == "недоступно"
    assert widget.inspector_recipe.text() == "recipe-hash"
    widget.track_table.selectRow(0)
    assert "объект" in widget.inspector_selection.text()
    assert "track-1" in widget.inspector_selection.text()


def test_compare_tab_pins_baseline_and_renders_typed_catalog_delta(qtbot):
    query = _CompareQuery()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        experiment_adapter=SequenceExperimentAdapter(query),
    )

    assert widget.run_table.rowCount() == 2
    assert widget.pin_baseline_button.isEnabled()
    qtbot.mouseClick(
        widget.pin_baseline_button,
        Qt.MouseButton.LeftButton,
    )

    assert widget.run_table.item(0, 0).text() == "★ baseline"
    assert "candidate_is_baseline" in widget.compare_status.text()

    widget.run_table.selectRow(1)

    assert "готово · исследовательское сравнение" in widget.compare_status.text()
    assert "одинаковый вход" in widget.compare_status.text()
    assert widget.compare_table.rowCount() == 1
    assert widget.compare_table.item(0, 0).text() == "metric"
    assert widget.compare_table.item(0, 1).text() == "готово"
    assert widget.compare_table.item(0, 5).text() == "2"
    assert widget.compare_table.item(0, 8).text() == "-1"
    assert widget.compare_table.item(0, 9).text() == "3"
    assert "готово · исследовательское сравнение · график" in (
        widget.compare_sample_status.text()
    )
    assert widget.compare_sample_table.isHidden()
    assert not widget.compare_sample_plot.isHidden()
    assert [point.value for point in widget.compare_sample_plot.series[0].points] == [
        1.0,
        1.0,
        1.0,
    ]
    baseline_call = next(
        item for item in reversed(query.presentation_calls) if item[0] == "baseline"
    )
    assert baseline_call[1] == 3
    assert baseline_call[2] == (2, 4)
    assert baseline_call[3].run_id == "baseline"
    assert baseline_call[3].input_ref == widget.snapshot.selection.input_ref

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.compare_sample_plot.frame_activated.emit(4)

    assert signal.args == [4]
    assert widget.snapshot.selection.timeline_frame_index == 4


def test_project_context_invalidation_clears_old_projection_before_refresh(
    qtbot,
):
    query = _CompareQuery()
    lifecycle = {"running": True, "cancelled": False}
    execution = SequenceExecutionAdapter(
        lambda _request: "unused",
        cancel=lambda: lifecycle.update(
            running=False,
            cancelled=True,
        ),
        is_running=lambda: lifecycle["running"],
        can_cancel_active=lambda: lifecycle["running"],
    )
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        experiment_adapter=SequenceExperimentAdapter(query),
        execution_adapter=execution,
    )
    qtbot.mouseClick(
        widget.pin_baseline_button,
        Qt.MouseButton.LeftButton,
    )
    widget.run_table.selectRow(1)
    assert widget.snapshot.baseline_ref is not None
    assert widget.snapshot.comparison is not None
    assert widget.typed_output_plot.series

    widget.invalidate_host_context()
    widget._refresh_timer.stop()

    assert lifecycle["cancelled"] is True
    assert widget.snapshot is None
    assert widget._view_model.context is None
    assert widget._view_model.selection is None
    assert widget._view_model.baseline_ref is None
    assert widget._view_model.comparison is None
    assert widget.run_table.rowCount() == 0
    assert widget.compare_table.rowCount() == 0
    assert widget.result_viewport_table.rowCount() == 0
    assert widget.typed_output_plot.series == ()
    assert widget.inspector_run.text() == "—"
    assert widget.run_button.isEnabled() is False
    assert "старые результаты очищены" in widget.status_label.text()

    widget._context_adapter._project_ref = lambda: "project-b"
    widget._context_adapter._project_revision = lambda: 3
    widget._context_adapter._timeline_state = lambda: {
        "frame_count": 8,
        "current_frame": 4,
        "timeline_id": "timeline-b",
        "timeline_revision": 1,
    }
    widget.refresh_from_host()

    assert widget.snapshot.context.project_ref == "project-b"
    assert widget.snapshot.context.timeline_id == "timeline-b"
    assert widget.snapshot.baseline_ref is None
    assert widget.snapshot.comparison is None
    assert widget.snapshot.selection.context_digest == (widget.snapshot.context.digest)
    assert "project-a" not in widget.scope_label.toolTip()

    widget._execution_adapter = SequenceExecutionAdapter(
        lambda _request: "unused",
        cancel=lambda: None,
        is_running=lambda: True,
        can_cancel_active=lambda: (_ for _ in ()).throw(
            RuntimeError("controller state unavailable")
        ),
    )
    widget.invalidate_host_context()
    widget._refresh_timer.stop()

    assert widget.snapshot is None
    assert widget._view_model.context is None
    assert "старые результаты очищены" in widget.status_label.text()
    assert "controller state unavailable" in widget.status_label.text()


def test_compare_tab_saves_and_navigates_project_bound_experiment(qtbot):
    query = _CompareQuery()
    persistence = _ExperimentPersistence()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        experiment_adapter=SequenceExperimentAdapter(query),
        experiment_persistence=persistence,
    )

    qtbot.mouseClick(
        widget.pin_baseline_button,
        Qt.MouseButton.LeftButton,
    )
    widget.run_table.selectRow(1)

    assert widget.save_experiment_button.isEnabled()
    qtbot.mouseClick(
        widget.save_experiment_button,
        Qt.MouseButton.LeftButton,
    )

    assert widget.experiment_table.rowCount() == 1
    assert "baseline → candidate" == (widget.experiment_table.item(0, 2).text())
    assert "пара 2–3 @ 3" == widget.experiment_table.item(0, 3).text()
    assert "metric · plot" in widget.experiment_table.item(0, 4).text()
    assert widget.experiment_table.item(0, 5).text() == "not_evaluated"
    assert len(persistence.library.experiments) == 1

    live_selection = widget.snapshot.selection
    requested = []
    widget.playhead_requested.connect(requested.append)
    widget.experiment_table.cellDoubleClicked.emit(0, 0)

    assert requested == []
    assert widget.snapshot.selection == live_selection
    # This metadata-only persistence double cannot issue verified read rights.
    assert widget.snapshot.experiment_read.status is SequencePresentationStatus.UNAVAILABLE


def test_compare_tab_renders_injected_typed_qualification_projection(qtbot):
    query = _CompareQuery()
    persistence = _ExperimentPersistence(
        qualification_record_ref="cvq:sha256:" + "a" * 64,
    )
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        experiment_adapter=SequenceExperimentAdapter(query),
        experiment_persistence=persistence,
        qualification_adapter=_ReadyQualificationProjection(),
    )

    qtbot.mouseClick(
        widget.pin_baseline_button,
        Qt.MouseButton.LeftButton,
    )
    widget.run_table.selectRow(1)
    qtbot.mouseClick(
        widget.save_experiment_button,
        Qt.MouseButton.LeftButton,
    )

    assert widget.experiment_table.rowCount() == 1
    assert widget.experiment_table.item(0, 5).text() == (
        "ready · complete · pass · current · scope: "
        "environment.synthetic.preview_non_release_non_ci.v1 / "
        f"cvpeq:sha256:{'b' * 64} / "
        "threshold.synthetic.preview_non_release_non_ci.v1 · "
        "metrics: metric.motion.endpoint_error.v1=0.2 px "
        "(pass, n=20)"
    )
    assert (
        widget.snapshot.qualification_records[0].record_ref == "cvq:sha256:" + "a" * 64
    )


def test_deferred_compare_coalesces_exact_candidate_and_baseline_read(qtbot):
    query = _CompareQuery()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        deferred_presentation=True,
        experiment_adapter=SequenceExperimentAdapter(query),
    )

    qtbot.mouseClick(
        widget.pin_baseline_button,
        Qt.MouseButton.LeftButton,
    )
    widget.run_table.selectRow(1)

    qtbot.waitUntil(
        lambda: (
            widget.snapshot is not None
            and widget.snapshot.sample_comparison is not None
            and widget.snapshot.sample_comparison.status
            is SequencePresentationStatus.READY
        ),
        timeout=3000,
    )
    assert widget.snapshot.sample_comparison.candidate_run_id == "candidate"
    assert {
        run_id for run_id, _budget, _viewport, _selection in (query.presentation_calls)
    } >= {"baseline", "candidate"}

    qtbot.mouseClick(
        widget.clear_baseline_button,
        Qt.MouseButton.LeftButton,
    )

    qtbot.waitUntil(
        lambda: (
            widget.snapshot is not None
            and widget.snapshot.baseline_ref is None
            and widget.snapshot.sample_comparison is None
            and widget.snapshot.presentation is not None
            and widget.snapshot.presentation.status is SequencePresentationStatus.READY
        ),
        timeout=3000,
    )


def test_result_presentation_links_observation_and_playhead_selection(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(),
    )

    assert widget.result_viewport_table.rowCount() == 3
    assert widget.result_observation_table.rowCount() == 1
    assert "готово · запуск flow-run" in widget.result_status.text()
    assert not widget.typed_output_plot.isHidden()
    assert widget.typed_output_table.isHidden()
    assert widget.typed_output_trajectory.isHidden()
    assert widget.typed_output_plot.series[0].unit == "px/frame"
    assert (
        widget.result_observation_table.horizontalHeaderItem(5).text() == "Схема данных"
    )
    assert all(
        '{"value":1.5}' not in (widget.result_observation_table.item(0, column).text())
        for column in range(widget.result_observation_table.columnCount())
    )

    widget.result_observation_table.selectRow(0)
    assert "наблюдение" in widget.inspector_selection.text()
    assert "metric-1" in widget.inspector_selection.text()

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.result_viewport_table.selectRow(2)

    assert signal.args == [4]
    assert "пара · кадр 4" in widget.inspector_selection.text()

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.typed_output_plot.frame_activated.emit(2)

    assert signal.args == [2]
    assert "пара · кадр 2" in widget.inspector_selection.text()


def test_missing_active_boolean_output_keeps_viewport_lane_visible(qtbot):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    output = widget.snapshot.presentation.output_presentation
    lane = SequenceBooleanLane("decision", "Decision", (
        SequenceBooleanPoint(3, 3, None, selected=True),
        SequenceBooleanPoint(4, 4, False),
    ))
    widget._render_output_presentation(replace(
        output, status=SequencePresentationStatus.EMPTY,
        columns=(), rows=(), series=(), boolean_lanes=(lane,),
    ))
    assert not widget.typed_output_plot.isHidden()
    assert widget.typed_output_plot.boolean_lanes == (lane,)
    assert widget.typed_output_plot.series == ()
    with qtbot.waitSignal(widget.playhead_requested) as activated:
        widget.typed_output_plot.frame_activated.emit(4)
    assert activated.args == [4]


def test_event_inventory_row_uses_shared_playhead_navigation(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_EventInventoryQuery(),
    )

    assert widget.entity_inventory_table.columnCount() == 6
    assert widget.entity_inventory_table.rowCount() == 1
    assert widget.entity_inventory_table.item(0, 0).text() == "activity_1"
    assert widget.entity_inventory_table.item(0, 1).text() == "activity"
    assert widget.entity_inventory_table.item(0, 3).text() == "1–3"

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.entity_inventory_table.selectRow(0)

    assert signal.args == [1]
    assert "activity_1" in widget.inspector_selection.text()
    assert "кадр 1" in widget.inspector_selection.text()


def test_issue_inventory_row_uses_bounded_timeline_navigation(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_IssueInventoryQuery(),
    )

    assert widget.issue_inventory_table.rowCount() == 1
    assert widget.issue_inventory_table.item(0, 1).text() == ("low_confidence")
    assert widget.issue_inventory_table.item(0, 3).text() == "2"

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.issue_inventory_table.selectRow(0)

    assert signal.args == [2]
    assert "проблема" in widget.inspector_selection.text()
    assert "low_confidence" in widget.inspector_selection.text()


def test_schema_selected_table_row_uses_shared_playhead_selection(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(SequenceOutputViewKind.TABLE),
    )

    assert not widget.typed_output_table.isHidden()
    assert widget.typed_output_plot.isHidden()
    assert widget.typed_output_trajectory.isHidden()
    assert widget.typed_output_table.columnCount() == 3
    assert widget.typed_output_table.horizontalHeaderItem(2).text() == (
        "Value [px/frame]"
    )
    assert widget.typed_output_table.rowCount() == 1
    widget.typed_output_table.clearSelection()

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.typed_output_table.selectRow(0)

    assert signal.args == [3]
    assert "пара · кадр 3" in widget.inspector_selection.text()


def test_schema_selected_trajectory_uses_shared_playhead_selection(qtbot):
    descriptor = _descriptor(
        "flow",
        "bounded_image_path",
        "Image path",
    )
    descriptor.sequence_input_pattern = "stateful_stream"
    descriptor.sequence_minimum_samples = 1
    descriptor.sequence_anchor_role = "sample"
    descriptor.sequence_boundary_policy = "require_complete"
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(SequenceOutputViewKind.TRAJECTORY),
        descriptors=(descriptor,),
    )

    assert not widget.typed_output_trajectory.isHidden()
    assert widget.typed_output_table.isHidden()
    assert widget.typed_output_plot.isHidden()
    assert tuple(
        point.timeline_frame_index for point in widget.typed_output_trajectory.points
    ) == (2, 3, 4)
    assert "frame_px" in widget.typed_output_status.text()
    assert "image_2d" in widget.typed_output_status.text()
    assert "similarity · корректно" in widget.inspector_transform.text()
    assert "origin_frame_to_current_frame" in (widget.inspector_transform.text())
    assert "t=(6, 3)" in widget.inspector_transform.text()
    assert "[1, 0, 6]" in widget.inspector_transform.text()
    assert "соответствий 8/10" in widget.inspector_transform.text()

    widget.typed_output_trajectory.setFocus()
    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        qtbot.keyClick(
            widget.typed_output_trajectory,
            Qt.Key.Key_Right,
        )

    assert signal.args == [4]
    assert "выборка · кадр 4" in widget.inspector_selection.text()


def test_schema_selected_pose_uses_typed_pose_inspector(qtbot):
    descriptor = _descriptor(
        "flow",
        "estimate_visual_odometry",
        "Visual odometry",
    )
    descriptor.sequence_input_pattern = "stateful_stream"
    descriptor.sequence_minimum_samples = 1
    descriptor.sequence_anchor_role = "sample"
    descriptor.sequence_boundary_policy = "require_complete"
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(
            SequenceOutputViewKind.TRAJECTORY,
            pose_3d=True,
        ),
        descriptors=(descriptor,),
    )

    assert not widget.typed_output_trajectory.isHidden()
    assert "camera_pose_plan_view" in widget.typed_output_status.text()
    assert "vo_origin_frame" in widget.typed_output_status.text()
    assert "camera_pose_se3 · корректно" in widget.inspector_pose.text()
    assert "current_camera_to_segment_origin_camera" in (widget.inspector_pose.text())
    assert "t=(3, 0, -6) unit_step" in widget.inspector_pose.text()
    assert "масштаб unit_step_unscaled" in widget.inspector_pose.text()
    assert "inline_calibration_sha256:test" in (widget.inspector_pose.text())
    assert "[1, 0, 0, 3]" in widget.inspector_pose.text()

    with qtbot.waitSignal(widget.playhead_requested, timeout=1000) as signal:
        widget.typed_output_trajectory.frame_activated.emit(4)

    assert signal.args == [4]
    assert "выборка · кадр 4" in widget.inspector_selection.text()


def test_unmapped_typed_pair_exports_verified_bounded_evidence(
    qtbot,
    monkeypatch,
    tmp_path,
):
    query = _EvidenceQuery()
    exporter = _CapturingTemporalEvidenceExport()
    evidence_adapter = SequenceEvidenceHandoffAdapter(query, exporter)
    destination = tmp_path / "evidence.json"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(destination), "Sequence evidence (*.json)"),
    )
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        evidence_handoff=evidence_adapter,
    )

    assert widget.snapshot.selected_run_id == "evidence-run"
    assert widget.snapshot.evidence_handoff is not None
    assert widget.snapshot.evidence_handoff.eligible
    assert widget.export_evidence_button.isEnabled()
    widget.presentation_tabs.setCurrentIndex(1)

    widget.export_evidence_button.click()

    assert destination.exists()
    assert len(exporter.calls) == 1
    request, request_path = exporter.calls[0]
    assert request_path == destination
    assert request.selection_kind == "pair"
    assert (request.start_frame, request.end_frame, request.anchor_frame) == (
        2,
        3,
        3,
    )
    assert request.output_kind == "metric"
    assert request.view_kind == "plot"
    assert request.typed_presentation["input_kind"] == "pair"
    assert request.typed_presentation["series"][0]["points"]
    state = widget.snapshot.evidence_handoff
    assert state is not None
    assert state.status is SequencePresentationStatus.READY
    assert state.artifact_path == str(destination)
    assert state.content_hash == hashlib.sha256(destination.read_bytes()).hexdigest()


def test_deferred_result_query_publishes_back_to_ui(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(),
        deferred_presentation=True,
    )

    qtbot.waitUntil(
        lambda: widget.result_observation_table.rowCount() == 1,
        timeout=2000,
    )
    assert "готово · запуск flow-run" in widget.result_status.text()


def test_shared_timeline_selection_updates_workspace_inspector(qtbot):
    widget, _activated = _workspace(
        qtbot,
        run_query=_PresentationQuery(),
    )
    host = _SharedTimelineHost()
    adapter = SequenceTimelineAdapter(host, parent=widget)
    widget.set_timeline_adapter(adapter, forward_navigation=False)

    host.go_to_frame_requested.emit(3)
    host.track_item_clicked.emit(
        "sequence.entity:metric-1",
        {
            "sequence_selection_kind": "entity",
            "timeline_frame_index": 3,
            "entity_ref": "metric-1",
            "output_kind": "metric",
        },
    )

    assert host.plugin is not None
    assert "объект" in widget.inspector_selection.text()
    assert "metric-1" in widget.inspector_selection.text()


def test_shared_timeline_viewport_requeries_bounded_presentation(qtbot):
    query = _PresentationQuery()
    widget, _activated = _workspace(
        qtbot,
        run_query=query,
        deferred_presentation=True,
    )
    host = _SharedTimelineHost()
    adapter = SequenceTimelineAdapter(host, parent=widget)
    widget.set_timeline_adapter(adapter, forward_navigation=False)

    host.viewport_changed.emit(4, 6)

    qtbot.waitUntil(
        lambda: (4, 6) in query.viewport_calls,
        timeout=2000,
    )
    qtbot.waitUntil(
        lambda: widget.snapshot is not None
        and widget.snapshot.presentation is not None
        and widget.snapshot.presentation.viewport_start == 4,
        timeout=2000,
    )
    assert widget.snapshot.presentation.viewport_end == 6
