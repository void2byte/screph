from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from types import SimpleNamespace

import pytest

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.result_store.temporal_store import (
    TemporalRunStoreError,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
    build_temporal_provider_registry,
)
from screen_selector.cv.sequences.adapters.capture_source import (
    CaptureSequenceContextAdapter,
)
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    SequenceCVAuthoringAdapter,
)
from screen_selector.cv.sequences.adapters.output_presentation import (
    build_sequence_output_presentation,
)
from screen_selector.cv.sequences.adapters.temporal_store_query import (
    SequenceResultQueryAdapter,
)
from screen_selector.cv.sequences.authoring_recipe import (
    build_sequence_authoring_state,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.application.selection import (
    SequenceSelectionCoordinator,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequenceInputBoundaryPolicy,
    SequenceInputPattern,
    SequenceInputPolicy,
    SequenceOutputViewKind,
    SequencePresentationStatus,
    SequenceScope,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)
from screen_selector.cv.sequences.input_focus import (
    resolve_sequence_active_input,
)
from screen_selector.cv.sequences.profile_projection import (
    GENERAL_SEQUENCE_PROFILE_ID,
    GENERAL_TRACKING_PROFILE_ID,
    build_default_sequence_profiles,
    project_temporal_providers,
)
from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.temporal.contracts import TemporalObservation
from screen_selector.cv.temporal.pose import CameraPoseSE3
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
)
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalEventContract,
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPose3DContract,
    TemporalPresentationKind,
    TemporalTransform2DContract,
    TemporalValueKind,
)
from screen_selector.cv.result_store.temporal_store import (
    TemporalRunIndexUnavailableError,
)


def _descriptor(
    provider_id: str,
    method_id: str,
    *,
    available: bool = True,
):
    default_registry = build_default_temporal_provider_registry()
    source = next(
        item
        for item in default_registry.descriptors()
        if bool(item.requires_seed_bbox)
        == (method_id == "track_single_bbox")
    )
    return SimpleNamespace(
        provider_id=provider_id,
        display_name=provider_id,
        output_kinds=("result",),
        available=available,
        unavailable_reason="dependency missing" if not available else "",
        requires_seed_bbox=method_id == "track_single_bbox",
        method_id=method_id,
        algorithm_id=f"algorithm.{provider_id}",
        implementation_id=f"implementation.{provider_id}",
        capability=replace(
            source.capability,
            method_id=method_id,
        ),
    )


def _context(
    *,
    timeline_id: str = "timeline-a",
    timeline_revision: int = 4,
) -> SequenceContext:
    return SequenceContext(
        project_ref="project-a",
        project_revision=2,
        timeline_id=timeline_id,
        timeline_revision=timeline_revision,
        source_frame_count=6,
        scope=SequenceScope(0, 5, 2),
        context_revision=1,
    )


def test_sequence_scope_and_context_digest_are_revision_bound():
    context = _context()
    assert context.source_ready
    assert context.scope is not None
    assert context.scope.frame_count == 6
    assert context.digest == _context().digest
    assert context.digest != _context(timeline_revision=5).digest

    with pytest.raises(ValueError, match="anchor_frame"):
        SequenceScope(2, 4, 1)


def test_provider_projection_uses_exact_method_ids_and_keeps_unknown_visible():
    cards = project_temporal_providers(
        (
            _descriptor("flow", "estimate_optical_flow"),
            _descriptor("tracker", "track_single_bbox"),
            _descriptor("future", "track_everything_somehow"),
        )
    )
    by_id = {item.provider_id: item for item in cards}

    assert by_id["flow"].input_pattern is SequenceInputPattern.FRAME_PAIR
    assert GENERAL_TRACKING_PROFILE_ID in by_id["tracker"].profile_ids
    assert not by_id["future"].available
    assert "точный input pattern" in by_id["future"].unavailable_reason


def test_general_profile_exposes_unimplemented_input_patterns_fail_closed():
    profile = next(
        item
        for item in build_default_sequence_profiles()
        if item.profile_id == GENERAL_SEQUENCE_PROFILE_ID
    )
    capabilities = {
        item.input_pattern: item
        for item in profile.input_capabilities
    }

    assert set(capabilities) == set(SequenceInputPattern)
    assert SequenceInputPattern.MULTI_STREAM not in profile.input_patterns
    assert SequenceInputPattern.OFFLINE_GLOBAL not in profile.input_patterns
    assert capabilities[SequenceInputPattern.MULTI_STREAM].issue_code == (
        "sequence_multi_stream_source_contract_unavailable"
    )
    assert capabilities[SequenceInputPattern.MULTI_STREAM].owner == (
        "capture.temporal_sources"
    )
    assert capabilities[SequenceInputPattern.OFFLINE_GLOBAL].issue_code == (
        "sequence_offline_global_execution_contract_unavailable"
    )
    assert capabilities[SequenceInputPattern.OFFLINE_GLOBAL].owner == (
        "cv.temporal.execution"
    )


def test_uav_trajectory_provider_declares_stateful_sequence_capability():
    registry = build_temporal_provider_registry(AppMode.UAV)
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == UavSparseStabilizationProcessor.processor_id
    )

    card = project_temporal_providers((descriptor,))[0]

    assert card.available is True
    assert card.input_pattern is SequenceInputPattern.STATEFUL_STREAM
    assert len(card.output_schemas) == 1
    assert (
        card.output_schemas[0].preferred_presentation
        is TemporalPresentationKind.TRAJECTORY
    )
    assert card.output_schemas[0].trajectory_kind == "image_2d"


def test_uav_pose_provider_declares_calibrated_stateful_capability():
    registry = build_temporal_provider_registry(AppMode.UAV)
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id
        == CalibratedMonocularVisualOdometryProcessor.processor_id
    )

    card = project_temporal_providers((descriptor,))[0]

    assert card.available is True
    assert card.input_pattern is SequenceInputPattern.STATEFUL_STREAM
    assert len(card.output_schemas) == 1
    schema = card.output_schemas[0]
    assert schema.trajectory_kind == "camera_pose_plan_view"
    assert schema.calibration_required is True
    assert schema.pose_3d is not None
    assert schema.pose_3d.scale_status == "unit_step_unscaled"


def test_general_profile_exposes_camera_motion_with_explicit_default_policy():
    registry = build_temporal_provider_registry(AppMode.GENERAL)
    descriptors = {
        item.provider_id: item for item in registry.descriptors()
    }
    stabilization = project_temporal_providers(
        (descriptors[UavSparseStabilizationProcessor.processor_id],)
    )[0]
    odometry = project_temporal_providers(
        (
            descriptors[
                CalibratedMonocularVisualOdometryProcessor.processor_id
            ],
        )
    )[0]

    assert stabilization.available is True
    assert stabilization.default_execution_supported is True
    assert stabilization.default_params["max_corners"] == 400
    with pytest.raises(TypeError):
        stabilization.default_params["max_corners"] = 10

    assert odometry.available is True
    assert odometry.default_execution_supported is False
    assert odometry.default_execution_issue_codes == (
        "sequence_camera_calibration_required",
    )
    assert odometry.default_params["calibration_width"] == 0
    assert odometry.default_params["fx"] == 0.0


def test_activity_event_provider_owns_window_and_interval_schema():
    registry = build_temporal_provider_registry(AppMode.GENERAL)
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.method_id == "detect_activity_events"
    )

    card = project_temporal_providers((descriptor,))[0]
    schema = card.output_schemas[0]

    assert card.available is True
    assert card.input_pattern is SequenceInputPattern.SLIDING_WINDOW
    assert card.input_policy.look_behind == 15
    assert card.input_policy.look_ahead == 15
    assert card.input_policy.boundary_policy is (
        SequenceInputBoundaryPolicy.CLIP
    )
    assert schema.alignment is TemporalOutputAlignment.SEGMENT
    assert schema.preferred_presentation is TemporalPresentationKind.TABLE
    assert schema.event == TemporalEventContract(
        event_id_path="event_id",
        event_type_path="event_type",
        state_path="state",
    )
    assert TemporalOutputSchema.from_mapping(schema.to_dict()) == schema


def test_frame_pair_focus_is_typed_revision_bound_and_fail_closed_at_boundary():
    context = _context()
    policy = SequenceInputPolicy(
        SequenceInputPattern.FRAME_PAIR,
        minimum_samples=2,
        pair_delta=1,
        anchor_role=SequenceInputAnchorRole.TARGET,
        boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
    )

    active = resolve_sequence_active_input(context, policy)

    assert active is not None
    assert active.complete
    assert isinstance(active.input_ref, SequenceFramePairRef)
    assert active.input_ref.reference.timeline_frame_index == 1
    assert active.input_ref.target.timeline_frame_index == 2
    assert active.input_ref.reference.context_digest == context.digest
    assert active.previous_anchor_frame == 1
    assert active.next_anchor_frame == 3

    boundary = resolve_sequence_active_input(
        replace(
            context,
            scope=SequenceScope(0, 5, 0),
        ),
        policy,
    )

    assert boundary is not None
    assert not boundary.complete
    assert boundary.input_ref is None
    assert boundary.issue_codes == (
        "sequence_pair_reference_outside_scope",
    )
    assert boundary.next_anchor_frame == 1


def test_declared_sliding_window_policy_is_projected_without_method_heuristic():
    descriptor = _descriptor("window-provider", "future_window_method")
    descriptor.sequence_input_pattern = "sliding_window"
    descriptor.sequence_minimum_samples = 2
    descriptor.sequence_look_behind = 2
    descriptor.sequence_look_ahead = 1
    descriptor.sequence_anchor_role = "center"
    descriptor.sequence_boundary_policy = "clip"

    method = project_temporal_providers((descriptor,))[0]
    context = replace(_context(), scope=SequenceScope(0, 5, 0))
    active = resolve_sequence_active_input(context, method.input_policy)

    assert method.available
    assert method.input_pattern is SequenceInputPattern.SLIDING_WINDOW
    assert active is not None and active.complete
    assert isinstance(active.input_ref, SequenceWindowRef)
    assert active.input_ref.first.timeline_frame_index == 0
    assert active.input_ref.last.timeline_frame_index == 1
    assert active.input_ref.clipped_before == 2
    assert active.issue_codes == ("sequence_window_clipped_before",)


class _Status(str, Enum):
    COMPLETED = "completed"


@dataclass(frozen=True)
class _Coverage:
    requested_count: int
    visited_count: int


@dataclass(frozen=True)
class _Run:
    run_id: str
    processor_id: str
    coverage: _Coverage
    status: _Status = _Status.COMPLETED
    issues: tuple[object, ...] = ()
    stale: bool = False
    stale_reason: str = ""


class _RunQuery:
    def __init__(self):
        self.list_calls = 0
        self.projection_calls = []
        self.runs = (
            _Run("current-flow", "flow", _Coverage(6, 6)),
            _Run("foreign-flow", "flow", _Coverage(6, 6)),
            _Run("foreign-project", "flow", _Coverage(6, 6)),
            _Run("legacy-unbound", "flow", _Coverage(6, 6)),
            _Run("current-track", "tracker", _Coverage(6, 4), issues=({},)),
        )
        self.snapshots = {
            "current-flow": {
                "project_ref": "project-a",
                "timeline_id": "timeline-a",
                "timeline_revision": 4,
            },
            "foreign-flow": {
                "project_ref": "project-a",
                "timeline_id": "timeline-b",
                "timeline_revision": 4,
            },
            "foreign-project": {
                "project_ref": "project-b",
                "timeline_id": "timeline-a",
                "timeline_revision": 4,
            },
            "legacy-unbound": {
                "timeline_id": "timeline-a",
                "timeline_revision": 4,
            },
            "current-track": {
                "project_ref": "project-a",
                "timeline_id": "timeline-a",
                "timeline_revision": 4,
                "entries": [
                    {
                        "sequence_number": sequence_number,
                        "timeline_placement": {
                            "timeline_frame_index": sequence_number + 10,
                        },
                    }
                    for sequence_number in range(5)
                ],
            },
        }

    def list_runs(self):
        self.list_calls += 1
        return self.runs

    def get_run_input_snapshot(self, run_id):
        return self.snapshots[run_id]

    def get_run(self, run_id):
        return next(item for item in self.runs if item.run_id == run_id)

    def get_run_config(self, run_id):
        return {
            "scope": "offline_range",
            "parameter_revision": 3,
            "execution_recipe_hash": f"recipe-{run_id}",
            "authored_recipe_digest": f"authored-{run_id}",
            "compiled_plan_digest": f"plan-{run_id}",
            "capability_plan": {"ready": True},
        }

    def get_run_provenance(self, _run_id):
        return {
            "implementation_id": "test.temporal",
            "runtime_id": "python",
        }

    def query_track_inventory(self, run_id):
        if run_id != "current-track":
            return ()
        return (
            SimpleNamespace(
                track_id="track-1",
                output_kind="track_observation",
                first_sequence=0,
                last_sequence=4,
                observation_count=5,
                tracked_count=4,
                lost_count=1,
                empty_count=1,
                keyframe_count=1,
                confidence_count=5,
                last_state="tracked",
                mean_confidence=0.8,
                minimum_confidence=0.5,
                maximum_confidence=0.9,
                state_spans=(
                    SimpleNamespace(
                        state="tracked",
                        first_sequence=0,
                        last_sequence=2,
                        observation_count=3,
                    ),
                    SimpleNamespace(
                        state="lost",
                        first_sequence=3,
                        last_sequence=3,
                        observation_count=1,
                    ),
                    SimpleNamespace(
                        state="tracked",
                        first_sequence=4,
                        last_sequence=4,
                        observation_count=1,
                    ),
                ),
                lifecycle_truncated=False,
            ),
        )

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
        self.projection_calls.append(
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
        points = []
        for frame in range(start_frame, end_frame + 1):
            payload = {
                "track_id": "track-1",
                "state": "tracked",
                "confidence": 0.75,
                "values": list(range(30)),
            }
            observation = TemporalObservation(
                frame,
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=frame,
                ),
                (
                    "track_observation"
                    if run_id == "current-track"
                    else "metric"
                ),
                payload,
            )
            points.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=frame,
                    observations=(observation,),
                    issue_codes=(),
                )
            )
        if max_points is not None:
            points = points[:max_points]
        return tuple(points)


def _metric_output_schema(
    *,
    alignment: TemporalOutputAlignment,
    preferred: TemporalPresentationKind,
) -> TemporalOutputSchema:
    fields = (
        TemporalOutputField(
            path="magnitude",
            label="Magnitude",
            value_kind=TemporalValueKind.FLOAT,
            unit="px/frame",
            plottable=True,
        ),
        TemporalOutputField(
            path="confidence",
            label="Confidence",
            value_kind=TemporalValueKind.FLOAT,
            unit="ratio",
            plottable=True,
        ),
        TemporalOutputField(
            path="state",
            label="State",
            value_kind=TemporalValueKind.TEXT,
            required=False,
        ),
    )
    return TemporalOutputSchema(
        output_kind="metric",
        schema_version="test.metric.v1",
        alignment=alignment,
        presentation_kinds=(
            (
                TemporalPresentationKind.TABLE,
                TemporalPresentationKind.PLOT,
            )
            if preferred is TemporalPresentationKind.PLOT
            else (TemporalPresentationKind.TABLE,)
        ),
        preferred_presentation=preferred,
        coordinate_space="source_image_px",
        clock_domain="timeline_frame",
        fields=fields,
    )


def _trajectory_output_schema(
    *,
    calibration_required: bool = False,
    transform_2d: bool = False,
) -> TemporalOutputSchema:
    fields = [
        TemporalOutputField(
            "image_path.x",
            "Image path X",
            TemporalValueKind.FLOAT,
            unit="px",
            role="trajectory_x",
        ),
        TemporalOutputField(
            "image_path.y",
            "Image path Y",
            TemporalValueKind.FLOAT,
            unit="px",
            role="trajectory_y",
        ),
        TemporalOutputField(
            "image_path.valid",
            "Valid",
            TemporalValueKind.BOOLEAN,
            role="trajectory_valid",
        ),
        TemporalOutputField(
            "image_path.coordinate_space",
            "Coordinate space",
            TemporalValueKind.TEXT,
            role="trajectory_coordinate_space",
        ),
        TemporalOutputField(
            "image_path.units",
            "Units",
            TemporalValueKind.TEXT,
            role="trajectory_units",
        ),
        TemporalOutputField(
            "image_path.trajectory_kind",
            "Trajectory kind",
            TemporalValueKind.TEXT,
            role="trajectory_kind",
        ),
        TemporalOutputField(
            "state",
            "State",
            TemporalValueKind.TEXT,
            role="state",
            required=False,
        ),
    ]
    if calibration_required:
        fields.append(
            TemporalOutputField(
                "image_path.calibration_ref",
                "Calibration",
                TemporalValueKind.TEXT,
                role="calibration_ref",
            )
        )
    return TemporalOutputSchema(
        output_kind="image_transform_path",
        schema_version="test.image_transform_path.v1",
        alignment=TemporalOutputAlignment.FRAME,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.TRAJECTORY,
        ),
        preferred_presentation=TemporalPresentationKind.TRAJECTORY,
        coordinate_space="frame_px",
        clock_domain="timeline_frame",
        fields=tuple(fields),
        trajectory_kind="image_2d",
        calibration_required=calibration_required,
        transform_2d=(
            TemporalTransform2DContract(
                path="raw_path_transform",
                transform_kind="image_2d",
                model="similarity",
                direction="source_to_target",
                source_space="frame_px",
                target_space="frame_px",
                translation_unit="px",
                rotation_unit="rad",
                frame_convention="origin_frame_to_current_frame",
            )
            if transform_2d
            else None
        ),
    )


def _pose_output_schema() -> TemporalOutputSchema:
    return TemporalOutputSchema(
        output_kind="camera_pose_se3",
        schema_version="test.camera_pose_se3_observation.v1",
        alignment=TemporalOutputAlignment.FRAME,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.TRAJECTORY,
        ),
        preferred_presentation=TemporalPresentationKind.TRAJECTORY,
        coordinate_space="vo_origin_frame",
        clock_domain="timeline_frame",
        fields=(
            TemporalOutputField(
                "camera_pose_sample.x",
                "Pose X",
                TemporalValueKind.FLOAT,
                unit="unit_step",
                role="trajectory_x",
            ),
            TemporalOutputField(
                "camera_pose_sample.y",
                "Pose Z",
                TemporalValueKind.FLOAT,
                unit="unit_step",
                role="trajectory_y",
            ),
            TemporalOutputField(
                "camera_pose_sample.valid",
                "Valid",
                TemporalValueKind.BOOLEAN,
                role="trajectory_valid",
            ),
            TemporalOutputField(
                "camera_pose_sample.coordinate_space",
                "Coordinate space",
                TemporalValueKind.TEXT,
                role="trajectory_coordinate_space",
            ),
            TemporalOutputField(
                "camera_pose_sample.units",
                "Units",
                TemporalValueKind.TEXT,
                role="trajectory_units",
            ),
            TemporalOutputField(
                "camera_pose_sample.trajectory_kind",
                "Trajectory kind",
                TemporalValueKind.TEXT,
                role="trajectory_kind",
            ),
            TemporalOutputField(
                "camera_pose_sample.calibration_ref",
                "Calibration",
                TemporalValueKind.TEXT,
                role="calibration_ref",
            ),
            TemporalOutputField(
                "camera_pose_sample.scale_status",
                "Scale status",
                TemporalValueKind.TEXT,
                role="scale_status",
            ),
            TemporalOutputField(
                "state",
                "State",
                TemporalValueKind.TEXT,
                role="state",
                required=False,
            ),
        ),
        trajectory_kind="camera_pose_plan_view",
        calibration_required=True,
        pose_3d=TemporalPose3DContract(
            path="camera_pose",
            pose_kind="camera_pose_se3",
            direction="current_camera_to_origin_camera",
            source_space="camera_frame",
            target_space="vo_origin_frame",
            translation_unit="unit_step",
            rotation_unit="rad",
            scale_status="unit_step_unscaled",
            frame_convention=(
                "current_camera_to_segment_origin_camera"
            ),
            trajectory_x_axis="x",
            trajectory_y_axis="z",
        ),
    )


class _SchemaRunQuery(_RunQuery):
    def __init__(
        self,
        schema: TemporalOutputSchema,
        *,
        payload_overrides: dict[str, object] | None = None,
    ):
        super().__init__()
        self.schema = schema
        self.payload_overrides = dict(payload_overrides or {})

    def get_run_provenance(self, run_id):
        return {
            **super().get_run_provenance(run_id),
            "output_schemas": [self.schema.to_dict()],
        }

    def project_to_timeline(self, *args, **kwargs):
        points = super().project_to_timeline(*args, **kwargs)
        projected = []
        for point in points:
            observation = point.observations[0]
            frame = point.timeline_frame_index
            payload = {
                "schema_version": self.schema.schema_version,
                "coordinate_space": self.schema.coordinate_space,
                "clock_domain": self.schema.clock_domain,
                "units": {
                    "magnitude": "px/frame",
                    "confidence": "ratio",
                },
                "magnitude": frame + 0.5,
                "confidence": 0.75,
                "state": "tracked",
                **self.payload_overrides,
            }
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=point.sequence_number,
                    observations=(replace(observation, payload=payload),),
                    issue_codes=point.issue_codes,
                )
            )
        return tuple(projected)


class _EventRunQuery(_RunQuery):
    def __init__(self, schema: TemporalOutputSchema):
        super().__init__()
        self.schema = schema
        self.snapshots["current-flow"]["entries"] = [
            {
                "sequence_number": frame,
                "timeline_placement": {
                    "timeline_frame_index": frame,
                },
            }
            for frame in range(6)
        ]

    def get_run_provenance(self, run_id):
        return {
            **super().get_run_provenance(run_id),
            "output_schemas": [self.schema.to_dict()],
        }

    def query_entity_inventory_page(
        self,
        _run_id,
        *,
        cursor="",
        limit=100,
    ):
        assert cursor == ""
        assert limit > 0
        return SimpleNamespace(
            items=(
                SimpleNamespace(
                    entity_id="activity_1",
                    entity_type="activity",
                    output_kind="temporal_event",
                    first_sequence=1,
                    last_sequence=3,
                    observation_count=3,
                    tracked_count=0,
                    lost_count=0,
                    empty_count=0,
                    keyframe_count=0,
                    last_state="end",
                    confidence_count=0,
                    mean_confidence=None,
                    minimum_confidence=None,
                    maximum_confidence=None,
                    lifecycle_truncated=False,
                ),
            ),
            next_cursor="",
            total_count=1,
        )

    def project_to_timeline(self, *args, **kwargs):
        points = super().project_to_timeline(*args, **kwargs)
        event_values = {
            0: ("activity_0", "inactive"),
            1: ("activity_1", "begin"),
            2: ("activity_1", "active"),
            3: ("activity_1", "end"),
            4: ("activity_2", "begin"),
            5: ("activity_2", "active"),
        }
        projected = []
        for point in points:
            frame = point.timeline_frame_index
            event_id, state = event_values[frame]
            observation = point.observations[0]
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=point.sequence_number,
                    observations=(
                        replace(
                            observation,
                            output_kind=self.schema.output_kind,
                            payload={
                                "schema_version": self.schema.schema_version,
                                "coordinate_space": (
                                    self.schema.coordinate_space
                                ),
                                "clock_domain": self.schema.clock_domain,
                                "units": {"activity_ratio": "ratio"},
                                "event_id": event_id,
                                "event_type": "activity",
                                "state": state,
                                "activity_ratio": 0.5,
                            },
                            empty=state == "inactive",
                        ),
                    ),
                    issue_codes=point.issue_codes,
                )
            )
        return tuple(projected)


class _TrajectoryRunQuery(_RunQuery):
    def __init__(
        self,
        schema: TemporalOutputSchema,
        *,
        sample_overrides: dict[str, object] | None = None,
        payload_overrides: dict[str, object] | None = None,
        transform_overrides: dict[str, object] | None = None,
        omit_transform: bool = False,
        invalid_frames: tuple[int, ...] = (),
    ):
        super().__init__()
        self.schema = schema
        self.sample_overrides = dict(sample_overrides or {})
        self.payload_overrides = dict(payload_overrides or {})
        self.transform_overrides = dict(transform_overrides or {})
        self.omit_transform = bool(omit_transform)
        self.invalid_frames = frozenset(int(item) for item in invalid_frames)

    def get_run_provenance(self, run_id):
        return {
            **super().get_run_provenance(run_id),
            "output_schemas": [self.schema.to_dict()],
        }

    def project_to_timeline(self, *args, **kwargs):
        points = super().project_to_timeline(*args, **kwargs)
        projected = []
        for point in points:
            frame = point.timeline_frame_index
            invalid = frame in self.invalid_frames
            image_path = {
                "x": float(frame * 2),
                "y": float(frame),
                "valid": not invalid,
                "coordinate_space": "frame_px",
                "units": "px",
                "trajectory_kind": "image_2d",
                **self.sample_overrides,
            }
            payload = {
                "schema_version": self.schema.schema_version,
                "clock_domain": self.schema.clock_domain,
                "image_path": image_path,
                "state": "invalid" if invalid else "valid",
            }
            if (
                self.schema.transform_2d is not None
                and not self.omit_transform
            ):
                target_ref = point.observations[0].source_frame_ref
                transform = FrameTransform2D(
                    matrix=(
                        (1.0, 0.0, float(frame * 2)),
                        (0.0, 1.0, float(frame)),
                        (0.0, 0.0, 1.0),
                    ),
                    model="similarity",
                    direction="source_to_target",
                    source_space="frame_px",
                    target_space="frame_px",
                    source_frame_ref=SourceFrameRef(
                        "asset-a",
                        "revision-a",
                        source_frame_ordinal=0,
                    ).to_dict(),
                    target_frame_ref=target_ref.to_dict(),
                    source_size=(100, 100),
                    target_size=(100, 100),
                    valid=True,
                    overlap_ratio=0.9,
                    inlier_count=8,
                    sample_count=10,
                    residual=0.25,
                ).to_data()
                transform.update(self.transform_overrides)
                payload["raw_path_transform"] = transform
            payload.update(self.payload_overrides)
            observation = replace(
                point.observations[0],
                output_kind=self.schema.output_kind,
                payload=payload,
                empty=invalid,
            )
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=point.sequence_number,
                    observations=(observation,),
                    issue_codes=point.issue_codes,
                )
            )
        return tuple(projected)


class _PoseRunQuery(_RunQuery):
    def __init__(
        self,
        schema: TemporalOutputSchema,
        *,
        sample_overrides: dict[str, object] | None = None,
        pose_overrides: dict[str, object] | None = None,
        omit_pose: bool = False,
        invalid_frames: tuple[int, ...] = (),
    ):
        super().__init__()
        self.schema = schema
        self.sample_overrides = dict(sample_overrides or {})
        self.pose_overrides = dict(pose_overrides or {})
        self.omit_pose = bool(omit_pose)
        self.invalid_frames = frozenset(int(item) for item in invalid_frames)
        self.calibration_ref = "inline_calibration_sha256:test"

    def get_run_provenance(self, run_id):
        return {
            **super().get_run_provenance(run_id),
            "output_schemas": [self.schema.to_dict()],
        }

    def project_to_timeline(self, *args, **kwargs):
        points = super().project_to_timeline(*args, **kwargs)
        projected = []
        for point in points:
            frame = point.timeline_frame_index
            invalid = frame in self.invalid_frames
            matrix = (
                (1.0, 0.0, 0.0, float(frame)),
                (0.0, 1.0, 0.0, 0.0),
                (0.0, 0.0, 1.0, float(-2 * frame)),
                (0.0, 0.0, 0.0, 1.0),
            )
            target_ref = SourceFrameRef(
                "asset-a",
                "revision-a",
                source_frame_ordinal=0,
            ).to_dict()
            pose = CameraPoseSE3(
                matrix=matrix,
                source_frame_ref=(
                    point.observations[0].source_frame_ref.to_dict()
                ),
                target_frame_ref=target_ref,
                calibration_ref=self.calibration_ref,
                valid=not invalid,
                inlier_count=8,
                sample_count=10,
                residual=0.25,
            ).to_data()
            pose.update(self.pose_overrides)
            sample = {
                "x": float(frame),
                "y": float(-2 * frame),
                "valid": not invalid,
                "coordinate_space": "vo_origin_frame",
                "units": "unit_step",
                "trajectory_kind": "camera_pose_plan_view",
                "calibration_ref": self.calibration_ref,
                "scale_status": "unit_step_unscaled",
                **self.sample_overrides,
            }
            payload = {
                "schema_version": self.schema.schema_version,
                "clock_domain": self.schema.clock_domain,
                "camera_pose_sample": sample,
                "state": "invalid" if invalid else "valid",
            }
            if not self.omit_pose:
                payload["camera_pose"] = pose
            observation = replace(
                point.observations[0],
                output_kind=self.schema.output_kind,
                payload=payload,
                empty=invalid,
            )
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=frame,
                    sequence_number=point.sequence_number,
                    observations=(observation,),
                    issue_codes=point.issue_codes,
                )
            )
        return tuple(projected)


def test_view_model_filters_foreign_runs_and_tracking_profile():
    query = SequenceResultQueryAdapter(_RunQuery())
    model = SequenceWorkspaceViewModel(
        lambda: (
            _descriptor("flow", "estimate_optical_flow"),
            _descriptor("tracker", "track_single_bbox"),
        ),
        query,
    )

    general = model.refresh(_context())
    assert [item.run_id for item in general.runs] == [
        "current-track",
        "current-flow",
    ]
    assert general.messages == ("Скрыто legacy runs без project binding: 1.",)
    assert general.selected_provider_id == "flow"
    selected_flow = model.select_run("current-flow")
    assert selected_flow.selected_run_detail is not None
    assert selected_flow.selected_run_detail.recipe_hash == "recipe-current-flow"
    assert (
        selected_flow.selected_run_detail.authored_recipe_digest
        == "authored-current-flow"
    )
    assert selected_flow.selected_run_detail.capability_ready is True
    assert selected_flow.selected_run_detail.implementation_id == "test.temporal"

    tracking = model.select_profile(GENERAL_TRACKING_PROFILE_ID)
    assert [item.provider_id for item in tracking.methods] == ["tracker"]
    assert [item.run_id for item in tracking.runs] == ["current-track"]
    assert [item.track_id for item in tracking.tracks] == ["track-1"]
    assert tracking.tracks[0].lost_count == 1
    assert [
        (span.state, span.start_frame, span.end_frame)
        for span in tracking.tracks[0].state_spans
    ] == [
        ("tracked", 10, 12),
        ("lost", 13, 13),
        ("tracked", 14, 14),
    ]


def test_track_lifecycle_projection_fails_closed_without_span_endpoint():
    raw_query = _RunQuery()
    raw_query.snapshots["current-track"]["entries"] = (
        raw_query.snapshots["current-track"]["entries"][:-1]
    )
    query = SequenceResultQueryAdapter(raw_query)

    with pytest.raises(
        TemporalRunStoreError,
        match="cannot be projected from the frozen input snapshot",
    ):
        query.get_context_track_inventory(_context(), "current-track")


def test_result_inventory_adapter_projects_paged_outputs_entities_and_issues():
    class _CatalogQuery(_RunQuery):
        def __init__(self):
            super().__init__()
            self.snapshots["current-flow"]["entries"] = [
                {
                    "sequence_number": index,
                    "timeline_placement": {
                        "timeline_frame_index": index + 4,
                    },
                }
                for index in range(3)
            ]

        def query_output_channel_page(
            self,
            _run_id,
            *,
            cursor="",
            limit=100,
        ):
            assert cursor == ""
            return SimpleNamespace(
                items=(
                    SimpleNamespace(
                        output_kind="metric",
                        first_sequence=0,
                        last_sequence=2,
                        observation_count=3,
                        empty_count=1,
                        entity_count=0,
                        confidence_count=3,
                        mean_confidence=0.7,
                        minimum_confidence=0.2,
                        maximum_confidence=0.9,
                    ),
                ),
                next_cursor="output-next",
                total_count=2,
            )

        def query_entity_inventory_page(
            self,
            _run_id,
            *,
            cursor="",
            limit=100,
        ):
            return SimpleNamespace(
                items=(
                    SimpleNamespace(
                        entity_id="entity-1",
                        output_kind="track_observation",
                        first_sequence=0,
                        last_sequence=2,
                        observation_count=3,
                        tracked_count=2,
                        lost_count=1,
                        empty_count=0,
                        keyframe_count=1,
                        last_state="tracked",
                        confidence_count=3,
                        mean_confidence=0.8,
                        minimum_confidence=0.5,
                        maximum_confidence=0.9,
                        lifecycle_truncated=False,
                    ),
                ),
                next_cursor="",
                total_count=1,
            )

        def query_issue_inventory_page(
            self,
            _run_id,
            *,
            cursor="",
            limit=100,
            severity="",
        ):
            assert severity == ""
            return SimpleNamespace(
                items=(
                    SimpleNamespace(
                        code="low_confidence",
                        severity="warning",
                        occurrence_count=2,
                        first_sequence=1,
                        last_sequence=2,
                        unscoped_count=0,
                        message_preview="below threshold",
                        message_truncated=False,
                        evidence_ref="evidence://low-confidence",
                    ),
                ),
                next_cursor="",
                total_count=1,
            )

    query = SequenceResultQueryAdapter(_CatalogQuery())
    inventory = query.get_context_result_inventory(
        _context(),
        "current-flow",
    )

    assert inventory.output_channels[0].output_kind == "metric"
    assert inventory.output_next_cursor == "output-next"
    assert inventory.entities[0].entity_id == "entity-1"
    assert inventory.issues[0].sequence_text == "1–2"
    assert inventory.issues[0].severity == "warning"
    assert inventory.issues[0].evidence_ref == "evidence://low-confidence"


def test_result_inventory_adapter_propagates_issue_severity_filter():
    class _FilteredQuery(_RunQuery):
        def __init__(self):
            super().__init__()
            self.snapshots["current-flow"]["entries"] = [
                {
                    "sequence_number": 0,
                    "timeline_placement": {
                        "timeline_frame_index": 4,
                    },
                }
            ]
            self.severity = None

        def query_issue_inventory_page(
            self,
            _run_id,
            *,
            cursor="",
            limit=100,
            severity="",
        ):
            self.severity = severity
            return SimpleNamespace(items=(), next_cursor="", total_count=0)

    raw_query = _FilteredQuery()
    query = SequenceResultQueryAdapter(raw_query)
    page = query.get_context_issue_page(
        _context(),
        "current-flow",
        severity="error",
    )

    assert page.items == ()
    assert raw_query.severity == "error"


def test_result_inventory_adapter_rejects_filtered_legacy_issue_query():
    class _LegacyIssueQuery(_RunQuery):
        def __init__(self):
            super().__init__()
            self.snapshots["current-flow"]["entries"] = [
                {
                    "sequence_number": 0,
                    "timeline_placement": {
                        "timeline_frame_index": 4,
                    },
                }
            ]

        def query_issue_inventory_page(
            self,
            _run_id,
            *,
            cursor="",
            limit=100,
        ):
            return SimpleNamespace(items=(), next_cursor="", total_count=0)

    query = SequenceResultQueryAdapter(_LegacyIssueQuery())

    with pytest.raises(TypeError, match="does not support severity filtering"):
        query.get_context_issue_page(
            _context(),
            "current-flow",
            severity="warning",
        )


def test_bounded_presentation_and_linked_selection_round_trip():
    raw_query = _RunQuery()
    query = SequenceResultQueryAdapter(raw_query)
    model = SequenceWorkspaceViewModel(
        lambda: (
            _descriptor("flow", "estimate_optical_flow"),
            _descriptor("tracker", "track_single_bbox"),
        ),
        query,
    )

    model.refresh(_context())
    snapshot = model.select_run("current-flow")

    assert snapshot.presentation is not None
    assert snapshot.presentation.status is SequencePresentationStatus.READY
    assert snapshot.presentation.anchor_frame == 2
    assert len(snapshot.presentation.timeline_points) == 6
    assert len(snapshot.presentation.active_observations) == 1
    observation = snapshot.presentation.active_observations[0]
    assert observation.entity_ref == "track-1"
    assert observation.confidence == 0.75
    assert observation.payload_truncated is True
    assert raw_query.projection_calls[-2:] == [
        ("current-flow", "timeline-a", 4, 0, 5, 200, True),
        ("current-flow", "timeline-a", 4, 1, 2, None, True),
    ]

    selected = model.select_observation(observation.observation_ref)
    assert selected.selection is not None
    assert selected.selection.focused_kind == "observation"
    assert selected.selection.sequence_number == 2
    assert selected.selection.observation_ref == observation.observation_ref


def test_bounded_observation_window_uses_existing_indexed_typed_query():
    raw_query = _RunQuery()
    raw_query.snapshots["current-track"]["entries"] = [
        {
            "sequence_number": frame,
            "timeline_placement": {
                "timeline_frame_index": frame,
            },
        }
        for frame in range(6)
    ]
    query = SequenceResultQueryAdapter(raw_query)

    samples = query.query_context_observation_window(
        _context(),
        "current-track",
        start_frame=1,
        end_frame=3,
    )

    assert [item.timeline_frame_index for item in samples] == [1, 2, 3]
    assert samples[0].observations[0].entity_ref == "track-1"
    assert samples[0].observations[0].output_kind == "track_observation"
    assert samples[0].issue_codes == (
        "sequence_output_schema_unavailable",
    )
    assert raw_query.projection_calls[-1] == (
        "current-track",
        "timeline-a",
        4,
        1,
        3,
        None,
        True,
    )


def test_bounded_observation_window_reuses_output_contract_validation():
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.FRAME,
        preferred=TemporalPresentationKind.TABLE,
    )
    valid = SequenceResultQueryAdapter(
        _SchemaRunQuery(schema)
    ).query_context_observation_window(
        _context(),
        "current-flow",
        start_frame=1,
        end_frame=2,
        output_kind="metric",
    )
    mismatched = SequenceResultQueryAdapter(
        _SchemaRunQuery(
            schema,
            payload_overrides={"clock_domain": "foreign_clock"},
        )
    ).query_context_observation_window(
        _context(),
        "current-flow",
        start_frame=1,
        end_frame=2,
        output_kind="metric",
    )

    assert all(not sample.issue_codes for sample in valid)
    assert all(
        sample.issue_codes
        == ("sequence_output_clock_domain_mismatch",)
        for sample in mismatched
    )


def test_pair_selection_queries_existing_bounded_catalog_and_builds_plot():
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.PAIR,
        preferred=TemporalPresentationKind.PLOT,
    )
    raw_query = _SchemaRunQuery(schema)
    descriptor = _descriptor("flow", "estimate_optical_flow")
    descriptor.output_kinds = ("metric",)
    descriptor.output_schemas = (schema,)
    query = SequenceResultQueryAdapter(
        raw_query,
        require_output_schema_presentation=True,
    )
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        query,
    )

    snapshot = model.refresh(_context())

    assert query.get_context_output_schemas(
        _context(),
        "current-flow",
    ) == (schema,)
    assert snapshot.selection is not None
    assert isinstance(snapshot.selection.input_ref, SequenceFramePairRef)
    assert (
        snapshot.selection.input_ref.reference.timeline_frame_index,
        snapshot.selection.input_ref.target.timeline_frame_index,
    ) == (1, 2)
    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.READY
    assert output.view_kind is SequenceOutputViewKind.PLOT
    assert output.input_kind == "pair"
    assert (output.input_start_frame, output.input_end_frame) == (1, 2)
    assert [row.timeline_frame_index for row in output.rows] == [2]
    assert len(output.payload_bindings) == 1
    assert output.payload_bindings[0].matches_selection(snapshot.selection)
    assert "value" not in output.payload_bindings[0].to_dict()
    assert [item.path for item in output.series] == [
        "magnitude",
        "confidence",
    ]
    assert [point.timeline_frame_index for point in output.series[0].points] == [
        0,
        1,
        2,
        3,
        4,
        5,
    ]
    assert raw_query.projection_calls[-1] == (
        "current-flow",
        "timeline-a",
        4,
        1,
        2,
        None,
        True,
    )

    panned = model.load_presentation(
        _context(),
        "current-flow",
        viewport=(4, 5),
    )
    assert panned is not None
    assert panned.output_presentation is not None
    assert [
        point.timeline_frame_index
        for point in panned.output_presentation.series[0].points
    ] == [2, 4, 5]
    assert [
        point.timeline_frame_index
        for point in panned.output_presentation.series[0].points
        if point.selected
    ] == [2]

    moved = model.select_timeline_frame(3)
    assert isinstance(moved.selection.input_ref, SequenceFramePairRef)
    shifted = model.load_presentation(_context(), "current-flow")
    assert shifted is not None
    assert shifted.anchor_frame == 3
    assert shifted.output_presentation is not None
    assert (
        shifted.output_presentation.input_start_frame,
        shifted.output_presentation.input_end_frame,
    ) == (2, 3)
    assert raw_query.projection_calls[-1][3:5] == (2, 3)

    mismatched_selection = replace(
        moved.selection,
        timeline_frame_index=4,
    )
    before_calls = len(raw_query.projection_calls)
    unavailable = query.query_context_presentation(
        _context(),
        "current-flow",
        selection=mismatched_selection,
    )
    assert unavailable.status is SequencePresentationStatus.UNAVAILABLE
    assert "anchor does not match" in unavailable.message
    assert len(raw_query.projection_calls) == before_calls


def test_pair_output_does_not_borrow_neighbouring_pair_result():
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.PAIR,
        preferred=TemporalPresentationKind.PLOT,
    )
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.FRAME_PAIR,
            minimum_samples=2,
            pair_delta=1,
            anchor_role=SequenceInputAnchorRole.TARGET,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        ),
    )
    raw_query = _SchemaRunQuery(schema)
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=1,
        end_frame=2,
        require_indexed=True,
    )
    missing_target = tuple(
        SimpleNamespace(**{**vars(item), "observations": ()})
        if item.timeline_frame_index == 2
        else item
        for item in projections
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=missing_target,
        active_projections=missing_target,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.EMPTY
    assert output.rows == ()
    assert all(
        not point.selected
        for series in output.series
        for point in series.points
    )


def test_stateful_output_uses_existing_bounded_query_for_trajectory():
    schema = _trajectory_output_schema(transform_2d=True)
    assert TemporalOutputSchema.from_mapping(schema.to_dict()) == schema
    raw_query = _TrajectoryRunQuery(schema)
    descriptor = _descriptor("flow", "bounded_image_path")
    descriptor.output_kinds = (schema.output_kind,)
    descriptor.output_schemas = (schema,)
    descriptor.sequence_input_pattern = "stateful_stream"
    descriptor.sequence_minimum_samples = 1
    descriptor.sequence_anchor_role = "sample"
    descriptor.sequence_boundary_policy = "require_complete"
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.selection is not None
    assert isinstance(
        snapshot.selection.input_ref,
        SequenceTimelineSampleRef,
    )
    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.READY
    assert output.view_kind is SequenceOutputViewKind.TRAJECTORY
    assert output.trajectory_kind == "image_2d"
    assert output.coordinate_space == "frame_px"
    assert output.calibration_required is False
    assert output.transform_2d_expected is True
    assert output.transform_2d is not None
    assert output.transform_2d.timeline_frame_index == 2
    assert output.transform_2d.translation_x == 4.0
    assert output.transform_2d.translation_y == 2.0
    assert output.transform_2d.rotation_radians == 0.0
    assert output.transform_2d.scale == 1.0
    assert output.transform_2d.source_frame_ordinal == 0
    assert output.transform_2d.target_frame_ordinal == 2
    assert output.transform_2d.frame_convention == (
        "origin_frame_to_current_frame"
    )
    assert [
        point.timeline_frame_index for point in output.trajectory_points
    ] == [0, 1, 2, 3, 4, 5]
    assert [
        point.timeline_frame_index
        for point in output.trajectory_points
        if point.selected
    ] == [2]
    assert raw_query.projection_calls[-1][3:5] == (2, 2)

    panned = model.load_presentation(
        _context(),
        "current-flow",
        viewport=(4, 5),
    )
    assert panned is not None
    assert panned.output_presentation is not None
    assert [
        point.timeline_frame_index
        for point in panned.output_presentation.trajectory_points
    ] == [2, 4, 5]
    assert {
        point.timeline_frame_index: point.segment_index
        for point in panned.output_presentation.trajectory_points
    } == {2: 0, 4: 1, 5: 1}
    assert [
        point.timeline_frame_index
        for point in panned.output_presentation.trajectory_points
        if point.selected
    ] == [2]
    assert panned.output_presentation.transform_2d is not None
    assert panned.output_presentation.transform_2d.target_frame_ordinal == 2

    model.select_timeline_frame(4)
    shifted = model.load_presentation(_context(), "current-flow")
    assert shifted is not None
    assert shifted.anchor_frame == 4
    assert shifted.output_presentation is not None
    assert [
        point.timeline_frame_index
        for point in shifted.output_presentation.trajectory_points
        if point.selected
    ] == [4]
    assert shifted.output_presentation.transform_2d is not None
    assert shifted.output_presentation.transform_2d.target_frame_ordinal == 4


def test_calibrated_pose_uses_bounded_query_and_typed_pose_projection():
    registry = build_temporal_provider_registry(AppMode.UAV)
    schema = registry.resolve_output_schema(
        CalibratedMonocularVisualOdometryProcessor.processor_id,
        "camera_pose_se3",
    )
    assert schema is not None
    assert TemporalOutputSchema.from_mapping(schema.to_dict()) == schema
    raw_query = _PoseRunQuery(schema)
    descriptor = _descriptor("flow", "estimate_visual_odometry")
    descriptor.output_kinds = (schema.output_kind,)
    descriptor.output_schemas = (schema,)
    descriptor.sequence_input_pattern = "stateful_stream"
    descriptor.sequence_minimum_samples = 1
    descriptor.sequence_anchor_role = "sample"
    descriptor.sequence_boundary_policy = "require_complete"
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.READY
    assert output.trajectory_kind == "camera_pose_plan_view"
    assert output.coordinate_space == "vo_origin_frame"
    assert output.calibration_required is True
    assert output.calibration_ref == raw_query.calibration_ref
    assert output.pose_3d_expected is True
    assert output.pose_3d is not None
    assert output.pose_3d.timeline_frame_index == 2
    assert output.pose_3d.translation_x == 2.0
    assert output.pose_3d.translation_y == 0.0
    assert output.pose_3d.translation_z == -4.0
    assert output.pose_3d.trajectory_coordinates() == (2.0, -4.0)
    assert output.pose_3d.scale_status == "unit_step_unscaled"
    assert output.pose_3d.translation_unit == "unit_step"
    assert output.pose_3d.source_frame_ordinal == 2
    assert output.pose_3d.target_frame_ordinal == 0
    assert [
        point.timeline_frame_index
        for point in output.trajectory_points
        if point.selected
    ] == [2]
    assert raw_query.projection_calls[-1][3:5] == (2, 2)

    model.select_timeline_frame(4)
    shifted = model.load_presentation(_context(), "current-flow")
    assert shifted is not None
    assert shifted.output_presentation is not None
    assert shifted.output_presentation.pose_3d is not None
    assert (
        shifted.output_presentation.pose_3d.source_frame_ordinal
        == 4
    )


@pytest.mark.parametrize(
    ("query_kwargs", "expected_issue"),
    (
        (
            {"omit_pose": True},
            "sequence_output_pose_missing",
        ),
        (
            {"pose_overrides": {"schema_version": "broken"}},
            "sequence_output_pose_schema_mismatch",
        ),
        (
            {
                "pose_overrides": {
                    "source_frame_ref": SourceFrameRef(
                        "asset-a",
                        "revision-a",
                        source_frame_ordinal=99,
                    ).to_dict()
                }
            },
            "sequence_output_pose_source_frame_mismatch",
        ),
        (
            {
                "pose_overrides": {
                    "calibration_ref": "inline_calibration_sha256:other"
                }
            },
            "sequence_output_pose_calibration_mismatch",
        ),
        (
            {
                "sample_overrides": {
                    "scale_status": "metric"
                }
            },
            "sequence_output_pose_scale_status_mismatch",
        ),
        (
            {
                "pose_overrides": {
                    "matrix": [
                        [1.0, 0.0, 0.0, 99.0],
                        [0.0, 1.0, 0.0, 0.0],
                        [0.0, 0.0, 1.0, -4.0],
                        [0.0, 0.0, 0.0, 1.0],
                    ]
                }
            },
            "sequence_output_pose_trajectory_mismatch",
        ),
    ),
)
def test_selected_pose_contract_mismatch_is_unavailable(
    query_kwargs,
    expected_issue,
):
    schema = _pose_output_schema()
    raw_query = _PoseRunQuery(schema, **query_kwargs)
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.STATEFUL_STREAM,
            minimum_samples=1,
            anchor_role=SequenceInputAnchorRole.SAMPLE,
            boundary_policy=(
                SequenceInputBoundaryPolicy.REQUIRE_COMPLETE
            ),
        ),
    )
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=2,
        end_frame=2,
        require_indexed=True,
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=projections,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert output.pose_3d_expected is True
    assert output.pose_3d is None
    assert expected_issue in output.issue_codes


@pytest.mark.parametrize(
    ("query_kwargs", "expected_issue"),
    (
        (
            {"omit_transform": True},
            "sequence_output_transform_missing",
        ),
        (
            {"transform_overrides": {"schema_version": "broken"}},
            "sequence_output_transform_schema_mismatch",
        ),
        (
            {"transform_overrides": {"model": "affine"}},
            "sequence_output_transform_model_mismatch",
        ),
        (
            {
                "transform_overrides": {
                    "direction": "target_to_source"
                }
            },
            "sequence_output_transform_direction_mismatch",
        ),
        (
            {
                "transform_overrides": {
                    "source_space": "stabilized_frame_px"
                }
            },
            "sequence_output_transform_source_space_mismatch",
        ),
        (
            {
                "transform_overrides": {
                    "target_space": "stabilized_frame_px"
                }
            },
            "sequence_output_transform_target_space_mismatch",
        ),
        (
            {
                "transform_overrides": {
                    "target_frame_ref": SourceFrameRef(
                        "asset-a",
                        "revision-a",
                        source_frame_ordinal=99,
                    ).to_dict()
                }
            },
            "sequence_output_transform_target_frame_mismatch",
        ),
        (
            {"transform_overrides": {"valid": False}},
            "sequence_output_transform_validity_mismatch",
        ),
        (
            {
                "transform_overrides": {
                    "matrix": [
                        [1.0, 0.0, 99.0],
                        [0.0, 1.0, 2.0],
                        [0.0, 0.0, 1.0],
                    ]
                }
            },
            "sequence_output_transform_translation_mismatch",
        ),
    ),
)
def test_selected_transform_contract_mismatch_is_unavailable(
    query_kwargs,
    expected_issue,
):
    schema = _trajectory_output_schema(transform_2d=True)
    raw_query = _TrajectoryRunQuery(schema, **query_kwargs)
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.STATEFUL_STREAM,
            minimum_samples=1,
            anchor_role=SequenceInputAnchorRole.SAMPLE,
            boundary_policy=(
                SequenceInputBoundaryPolicy.REQUIRE_COMPLETE
            ),
        ),
    )
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=2,
        end_frame=2,
        require_indexed=True,
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=projections,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert output.transform_2d_expected is True
    assert output.transform_2d is None
    assert expected_issue in output.issue_codes


def test_invalid_trajectory_sample_breaks_path_and_is_explicit_partial():
    schema = _trajectory_output_schema()
    raw_query = _TrajectoryRunQuery(schema, invalid_frames=(3,))
    descriptor = _descriptor("flow", "bounded_image_path")
    descriptor.output_kinds = (schema.output_kind,)
    descriptor.output_schemas = (schema,)
    descriptor.sequence_input_pattern = "stateful_stream"
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.PARTIAL
    assert output.trajectory_gap_frames == (3,)
    assert "sequence_trajectory_gap" in output.issue_codes
    assert [
        (point.timeline_frame_index, point.segment_index)
        for point in output.trajectory_points
    ] == [(0, 0), (1, 0), (2, 0), (4, 1), (5, 1)]

    model.select_timeline_frame(3)
    selected_gap = model.load_presentation(_context(), "current-flow")
    assert selected_gap is not None
    assert selected_gap.output_presentation is not None
    assert (
        selected_gap.output_presentation.status
        is SequencePresentationStatus.EMPTY
    )
    assert all(
        not point.selected
        for point in selected_gap.output_presentation.trajectory_points
    )


@pytest.mark.parametrize(
    ("sample_overrides", "payload_overrides", "expected_issue"),
    (
        (
            {"coordinate_space": "world_m"},
            {},
            "sequence_output_coordinate_space_mismatch",
        ),
        (
            {"units": "m"},
            {},
            "sequence_output_units_mismatch",
        ),
        (
            {"trajectory_kind": "projected_scene_2d"},
            {},
            "sequence_output_trajectory_kind_mismatch",
        ),
        (
            {},
            {"clock_domain": "capture_monotonic"},
            "sequence_output_clock_domain_mismatch",
        ),
    ),
)
def test_trajectory_contract_mismatch_is_unavailable(
    sample_overrides,
    payload_overrides,
    expected_issue,
):
    schema = _trajectory_output_schema()
    raw_query = _TrajectoryRunQuery(
        schema,
        sample_overrides=sample_overrides,
        payload_overrides=payload_overrides,
    )
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.STATEFUL_STREAM,
            minimum_samples=1,
            anchor_role=SequenceInputAnchorRole.SAMPLE,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        ),
    )
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=0,
        end_frame=5,
        require_indexed=True,
    )
    active_projections = tuple(
        item
        for item in projections
        if item.timeline_frame_index == 2
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=active_projections,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert expected_issue in output.issue_codes
    assert output.trajectory_points == ()


def test_calibration_required_trajectory_fails_closed_when_ref_is_missing():
    schema = _trajectory_output_schema(calibration_required=True)
    raw_query = _TrajectoryRunQuery(schema)
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.STATEFUL_STREAM,
            minimum_samples=1,
            anchor_role=SequenceInputAnchorRole.SAMPLE,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        ),
    )
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=2,
        end_frame=2,
        require_indexed=True,
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=projections,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert (
        "sequence_output_calibration_unavailable"
        in output.issue_codes
    )
    assert output.trajectory_points == ()


def test_window_selection_uses_same_query_and_schema_selects_table():
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.WINDOW,
        preferred=TemporalPresentationKind.TABLE,
    )
    raw_query = _SchemaRunQuery(schema)
    descriptor = _descriptor("flow", "bounded_window_metric")
    descriptor.output_kinds = ("metric",)
    descriptor.output_schemas = (schema,)
    descriptor.sequence_input_pattern = "sliding_window"
    descriptor.sequence_minimum_samples = 3
    descriptor.sequence_look_behind = 1
    descriptor.sequence_look_ahead = 1
    descriptor.sequence_anchor_role = "center"
    descriptor.sequence_boundary_policy = "require_complete"
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.selection is not None
    assert isinstance(snapshot.selection.input_ref, SequenceWindowRef)
    assert (
        snapshot.selection.input_ref.first.timeline_frame_index,
        snapshot.selection.input_ref.last.timeline_frame_index,
    ) == (1, 3)
    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.READY
    assert output.view_kind is SequenceOutputViewKind.TABLE
    assert output.input_kind == "window"
    assert (output.input_start_frame, output.input_end_frame) == (1, 3)
    assert [row.timeline_frame_index for row in output.rows] == [2]
    assert output.series == ()
    assert raw_query.projection_calls[-1][3:5] == (1, 3)


def test_activity_event_window_uses_indexed_query_and_typed_intervals():
    owner = next(
        item
        for item in build_temporal_provider_registry(
            AppMode.GENERAL
        ).descriptors()
        if item.method_id == "detect_activity_events"
    )
    schema = owner.output_schemas[0]
    descriptor = _descriptor("flow", owner.method_id)
    descriptor.output_kinds = owner.output_kinds
    descriptor.output_schemas = owner.output_schemas
    descriptor.sequence_input_pattern = owner.sequence_input_pattern
    descriptor.sequence_minimum_samples = owner.sequence_minimum_samples
    descriptor.sequence_look_behind = owner.sequence_look_behind
    descriptor.sequence_look_ahead = owner.sequence_look_ahead
    descriptor.sequence_anchor_role = owner.sequence_anchor_role
    descriptor.sequence_boundary_policy = owner.sequence_boundary_policy
    raw_query = _EventRunQuery(schema)
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.selection is not None
    assert isinstance(snapshot.selection.input_ref, SequenceWindowRef)
    assert snapshot.presentation is not None
    output = snapshot.presentation.output_presentation
    assert output is not None
    assert output.status is SequencePresentationStatus.READY
    assert output.view_kind is SequenceOutputViewKind.TABLE
    assert output.alignment == "segment"
    assert output.input_kind == "window"
    assert (output.input_start_frame, output.input_end_frame) == (0, 5)
    assert [item.event_id for item in output.event_intervals] == [
        "activity_1",
        "activity_2",
    ]
    assert (
        output.event_intervals[0].start_frame,
        output.event_intervals[0].end_frame,
        output.event_intervals[0].terminal_state,
        output.event_intervals[0].selected,
    ) == (1, 3, "end", True)
    assert output.event_intervals[1].clipped_after is True
    assert [row.timeline_frame_index for row in output.rows] == [1, 4]
    assert output.rows[0].values[:5] == (
        "activity_1",
        "activity",
        1,
        3,
        "end",
    )
    assert output.series == ()
    assert raw_query.projection_calls[-1] == (
        "current-flow",
        "timeline-a",
        4,
        0,
        5,
        200,
        True,
    )
    assert snapshot.result_inventory is not None
    event_row = snapshot.result_inventory.entities[0]
    assert (
        event_row.entity_id,
        event_row.entity_type,
        event_row.start_frame,
        event_row.end_frame,
    ) == ("activity_1", "activity", 1, 3)

    selected = model.select_entity(
        "activity_1",
        output_kind="temporal_event",
    )

    assert selected.selection is not None
    assert selected.selection.timeline_frame_index == 1
    assert selected.selection.entity_ref == "activity_1"
    assert selected.selection.output_kind == "temporal_event"


def test_activity_event_contract_violation_has_no_plausible_table():
    owner = next(
        item
        for item in build_temporal_provider_registry(
            AppMode.GENERAL
        ).descriptors()
        if item.method_id == "detect_activity_events"
    )
    raw_query = _EventRunQuery(owner.output_schemas[0])
    projections = list(
        raw_query.project_to_timeline(
            "current-flow",
            timeline_id="timeline-a",
            timeline_revision=4,
            start_frame=0,
            end_frame=5,
            require_indexed=True,
        )
    )
    observation = projections[2].observations[0]
    projections[2] = SimpleNamespace(
        **{
            **vars(projections[2]),
            "observations": (
                replace(
                    observation,
                    payload={**observation.payload, "state": "probable"},
                ),
            ),
        }
    )
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.SLIDING_WINDOW,
            minimum_samples=1,
            look_behind=15,
            look_ahead=15,
            anchor_role=SequenceInputAnchorRole.CENTER,
            boundary_policy=SequenceInputBoundaryPolicy.CLIP,
        ),
    )

    output = build_sequence_output_presentation(
        owner.output_schemas[0],
        input_ref=active.input_ref,
        viewport_projections=tuple(projections),
        active_projections=tuple(projections),
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert "sequence_event_state_invalid" in output.issue_codes
    assert output.rows == ()
    assert output.event_intervals == ()


@pytest.mark.parametrize(
    ("payload_overrides", "expected_issue"),
    (
        (
            {"schema_version": "test.metric.v2"},
            "sequence_output_schema_mismatch",
        ),
        (
            {"schema_version": ""},
            "sequence_output_schema_mismatch",
        ),
        (
            {"coordinate_space": "normalized_image"},
            "sequence_output_coordinate_space_mismatch",
        ),
        (
            {"coordinate_space": ""},
            "sequence_output_coordinate_space_mismatch",
        ),
        (
            {"clock_domain": "capture_monotonic"},
            "sequence_output_clock_domain_mismatch",
        ),
        (
            {"clock_domain": ""},
            "sequence_output_clock_domain_mismatch",
        ),
        (
            {
                "units": {
                    "magnitude": "m/s",
                    "confidence": "ratio",
                }
            },
            "sequence_output_units_mismatch",
        ),
        (
            {"units": {}},
            "sequence_output_units_mismatch",
        ),
    ),
)
def test_output_contract_mismatch_is_explicitly_unavailable(
    payload_overrides,
    expected_issue,
):
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.PAIR,
        preferred=TemporalPresentationKind.PLOT,
    )
    raw_query = _SchemaRunQuery(
        schema,
        payload_overrides=payload_overrides,
    )
    context = _context()
    active = resolve_sequence_active_input(
        context,
        SequenceInputPolicy(
            SequenceInputPattern.FRAME_PAIR,
            minimum_samples=2,
            pair_delta=1,
            anchor_role=SequenceInputAnchorRole.TARGET,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        ),
    )
    assert active.input_ref is not None
    projections = raw_query.project_to_timeline(
        "current-flow",
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        start_frame=1,
        end_frame=2,
        require_indexed=True,
    )

    output = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=projections,
        fallback_anchor=2,
    )

    assert output.status is SequencePresentationStatus.UNAVAILABLE
    assert expected_issue in output.issue_codes
    assert output.rows == ()
    assert output.series == ()


def test_query_propagates_output_contract_mismatch_without_ui_fallback():
    schema = _metric_output_schema(
        alignment=TemporalOutputAlignment.PAIR,
        preferred=TemporalPresentationKind.PLOT,
    )
    raw_query = _SchemaRunQuery(
        schema,
        payload_overrides={
            "units": {
                "magnitude": "m/s",
                "confidence": "ratio",
            }
        },
    )
    descriptor = _descriptor("flow", "estimate_optical_flow")
    descriptor.output_kinds = ("metric",)
    descriptor.output_schemas = (schema,)
    model = SequenceWorkspaceViewModel(
        lambda: (descriptor,),
        SequenceResultQueryAdapter(
            raw_query,
            require_output_schema_presentation=True,
        ),
    )

    snapshot = model.refresh(_context())

    assert snapshot.presentation is not None
    assert (
        snapshot.presentation.status
        is SequencePresentationStatus.UNAVAILABLE
    )
    assert snapshot.presentation.output_presentation is not None
    assert (
        "sequence_output_units_mismatch"
        in snapshot.presentation.output_presentation.issue_codes
    )
    assert snapshot.presentation.output_presentation.rows == ()
    assert snapshot.presentation.output_presentation.series == ()


def test_strict_typed_query_does_not_fall_back_without_persisted_schema():
    raw_query = _RunQuery()

    presentation = SequenceResultQueryAdapter(
        raw_query,
        require_output_schema_presentation=True,
    ).query_context_presentation(
        _context(),
        "current-flow",
    )

    assert presentation.status is SequencePresentationStatus.UNAVAILABLE
    assert presentation.output_presentation is None
    assert "persisted output schema" in presentation.message
    assert raw_query.projection_calls == []


def test_bounded_entity_and_issue_selection_use_the_shared_typed_state():
    query = SequenceResultQueryAdapter(_RunQuery())
    model = SequenceWorkspaceViewModel(
        lambda: (_descriptor("flow", "estimate_optical_flow"),),
        query,
    )
    snapshot = model.refresh(_context())
    assert snapshot.presentation is not None
    issue_presentation = replace(
        snapshot.presentation,
        status=SequencePresentationStatus.PARTIAL,
        timeline_points=tuple(
            replace(point, issue_codes=("low_confidence",))
            if point.timeline_frame_index == 2
            else point
            for point in snapshot.presentation.timeline_points
        ),
    )
    model.apply_presentation(
        context_digest=snapshot.context.digest,
        run_id=snapshot.selected_run_id,
        presentation=issue_presentation,
    )

    entity = model.select_entity("track-1", output_kind="metric")
    assert entity.selection is not None
    assert entity.selection.focused_kind == "entity"
    assert entity.selection.entity_ref == "track-1"

    issue = model.select_issue(
        "low_confidence",
        timeline_frame_index=2,
        sequence_number=2,
    )
    assert issue.selection is not None
    assert issue.selection.focused_kind == "issue"
    assert issue.selection.issue_code == "low_confidence"


def test_result_projection_limits_viewport_before_store_query():
    raw_query = _RunQuery()
    query = SequenceResultQueryAdapter(raw_query)
    context = SequenceContext(
        project_ref="project-a",
        project_revision=2,
        timeline_id="timeline-a",
        timeline_revision=4,
        source_frame_count=1000,
        scope=SequenceScope(0, 999, 500),
        context_revision=1,
    )

    presentation = query.query_context_presentation(
        context,
        "current-flow",
        max_points=200,
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.viewport_start == 400
    assert presentation.viewport_end == 599
    assert presentation.viewport_clipped is True
    assert len(presentation.timeline_points) == 200
    assert raw_query.projection_calls[-2:] == [
        ("current-flow", "timeline-a", 4, 400, 599, 200, True),
        ("current-flow", "timeline-a", 4, 500, 500, None, True),
    ]


def test_requested_viewport_requeries_only_indexed_visible_range():
    raw_query = _RunQuery()
    query = SequenceResultQueryAdapter(raw_query)

    presentation = query.query_context_presentation(
        _context(),
        "current-flow",
        viewport=(4, 5),
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.viewport_start == 4
    assert presentation.viewport_end == 5
    # The linked playhead/anchor sample remains available even when panned
    # outside the visible bounded viewport.
    assert presentation.anchor_frame == 2
    assert raw_query.projection_calls[-2:] == [
        ("current-flow", "timeline-a", 4, 4, 5, 200, True),
        ("current-flow", "timeline-a", 4, 2, 2, None, True),
    ]


def test_stale_run_has_typed_status_before_any_bounded_read():
    raw_query = _RunQuery()
    raw_query.runs = (
        *raw_query.runs,
        _Run(
            "stale-flow",
            "flow",
            _Coverage(6, 6),
            stale=True,
            stale_reason="source revision changed",
        ),
    )
    raw_query.snapshots["stale-flow"] = {
        "project_ref": "project-a",
        "timeline_id": "timeline-a",
        "timeline_revision": 4,
    }

    presentation = SequenceResultQueryAdapter(
        raw_query
    ).query_context_presentation(
        _context(),
        "stale-flow",
    )

    assert presentation.status is SequencePresentationStatus.STALE
    assert presentation.run_status == "completed"
    assert "source revision changed" in presentation.message
    assert presentation.output_presentation is None
    assert raw_query.projection_calls == []


def test_bounded_observation_exposes_only_explicit_spatial_geometry():
    raw_query = _RunQuery()
    original = raw_query.project_to_timeline

    def contracted(*args, **kwargs):
        points = original(*args, **kwargs)
        projected = []
        for point in points:
            observation = point.observations[0]
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=point.timeline_frame_index,
                    sequence_number=point.sequence_number,
                    issue_codes=point.issue_codes,
                    observations=(
                        replace(
                            observation,
                            payload={
                                **dict(observation.payload),
                                "bbox": [10, 20, 30, 40],
                                "bbox_coordinate_contract": {
                                    "space": "canvas_image",
                                    "units": "px",
                                    "origin": "top_left",
                                },
                            },
                        ),
                    ),
                )
            )
        return tuple(projected)

    raw_query.project_to_timeline = contracted
    presentation = SequenceResultQueryAdapter(
        raw_query
    ).query_context_presentation(
        _context(),
        "current-flow",
    )

    geometry = presentation.active_observations[0].spatial_geometry
    assert geometry["kind"] == "bbox_xywh"
    assert geometry["coordinate_space"] == "canvas_image"
    assert tuple(geometry["bbox"]) == (10, 20, 30, 40)


def test_bounded_observation_preserves_explicit_polygon_outline():
    raw_query = _RunQuery()
    original = raw_query.project_to_timeline

    def contracted(*args, **kwargs):
        points = original(*args, **kwargs)
        projected = []
        for point in points:
            observation = point.observations[0]
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=point.timeline_frame_index,
                    sequence_number=point.sequence_number,
                    issue_codes=point.issue_codes,
                    observations=(
                        replace(
                            observation,
                            payload={
                                **dict(observation.payload),
                                "regions": [
                                    {
                                        "bbox": [10, 20, 30, 30],
                                        "outline": [
                                            [10, 20],
                                            [40, 20],
                                            [35, 50],
                                            [12, 45],
                                        ],
                                    }
                                ],
                                "spatial_coordinate_contract": {
                                    "space": "canvas_image",
                                    "units": "px",
                                    "origin": "top_left",
                                },
                            },
                        ),
                    ),
                )
            )
        return tuple(projected)

    raw_query.project_to_timeline = contracted
    presentation = SequenceResultQueryAdapter(
        raw_query
    ).query_context_presentation(
        _context(),
        "current-flow",
    )

    geometry = presentation.active_observations[0].spatial_geometry
    assert geometry["kind"] == "overlay"
    assert geometry["regions"][0]["outline"] == (
        (10.0, 20.0),
        (40.0, 20.0),
        (35.0, 50.0),
        (12.0, 45.0),
    )


def test_bounded_observation_caps_spatial_overlay_collections():
    raw_query = _RunQuery()
    original = raw_query.project_to_timeline

    def contracted(*args, **kwargs):
        points = original(*args, **kwargs)
        projected = []
        for point in points:
            observation = point.observations[0]
            projected.append(
                SimpleNamespace(
                    timeline_frame_index=point.timeline_frame_index,
                    sequence_number=point.sequence_number,
                    issue_codes=point.issue_codes,
                    observations=(
                        replace(
                            observation,
                            payload={
                                **dict(observation.payload),
                                "regions": [
                                    {"bbox": [index, 1, 2, 3]}
                                    for index in range(80)
                                ],
                                "vectors": [
                                    {
                                        "x": index,
                                        "y": 1,
                                        "dx": 2,
                                        "dy": 3,
                                    }
                                    for index in range(300)
                                ],
                                "spatial_coordinate_contract": {
                                    "space": "canvas_image",
                                    "units": "px",
                                    "origin": "top_left",
                                },
                            },
                        ),
                    ),
                )
            )
        return tuple(projected)

    raw_query.project_to_timeline = contracted
    presentation = SequenceResultQueryAdapter(
        raw_query
    ).query_context_presentation(
        _context(),
        "current-flow",
    )

    geometry = presentation.active_observations[0].spatial_geometry
    assert geometry["kind"] == "overlay"
    assert len(geometry["regions"]) == 64
    assert len(geometry["vectors"]) == 256


def test_bounded_presentation_fails_closed_when_index_is_unavailable():
    raw_query = _RunQuery()

    def unavailable(*_args, **_kwargs):
        raise TemporalRunIndexUnavailableError("frame index missing")

    raw_query.project_to_timeline = unavailable
    presentation = SequenceResultQueryAdapter(raw_query).query_context_presentation(
        _context(),
        "current-flow",
    )

    assert presentation.status is SequencePresentationStatus.UNAVAILABLE
    assert "Bounded-проекция недоступна" in presentation.message


def test_deferred_presentation_accepts_only_current_context_and_run():
    raw_query = _RunQuery()
    model = SequenceWorkspaceViewModel(
        lambda: (_descriptor("flow", "estimate_optical_flow"),),
        SequenceResultQueryAdapter(raw_query),
        defer_presentation_queries=True,
    )
    context = _context()

    snapshot = model.refresh(context)
    assert snapshot.presentation is None
    assert raw_query.projection_calls == []
    request = model.presentation_request()
    assert request is not None
    request_context, run_id, context_digest = request
    loading = model.begin_presentation_load(
        context_digest=context_digest,
        run_id=run_id,
    )
    assert (
        loading.presentation.status
        is SequencePresentationStatus.LOADING
    )
    presentation = model.load_presentation(request_context, run_id)
    applied = model.apply_presentation(
        context_digest=context_digest,
        run_id=run_id,
        presentation=presentation,
    )

    assert applied.presentation is presentation
    with pytest.raises(RuntimeError, match="stale context or run"):
        model.apply_presentation(
            context_digest="stale",
            run_id=run_id,
            presentation=presentation,
        )


def test_playhead_only_refresh_reuses_run_metadata_inventory():
    raw_query = _RunQuery()
    model = SequenceWorkspaceViewModel(
        lambda: (_descriptor("flow", "estimate_optical_flow"),),
        SequenceResultQueryAdapter(raw_query),
        defer_presentation_queries=True,
    )
    context = _context()
    model.refresh(context)

    moved = model.refresh(
        replace(
            context,
            scope=SequenceScope(0, 5, 4),
            context_revision=context.context_revision + 1,
        )
    )

    assert raw_query.list_calls == 1
    assert moved.context.scope.anchor_frame == 4
    assert moved.selection.timeline_frame_index == 4
    assert moved.presentation is None


def test_selection_coordinator_deduplicates_and_rejects_stale_context():
    context = _context()
    coordinator = SequenceSelectionCoordinator()
    initial = coordinator.bind_context(context, run_id="current-flow")

    repeated = coordinator.select_timeline_frame(context, 2)
    moved = coordinator.select_timeline_frame(context, 4)

    assert repeated is initial
    assert moved.revision == initial.revision + 1
    with pytest.raises(RuntimeError, match="stale context"):
        coordinator.select_timeline_frame(
            replace(context, timeline_revision=5),
            4,
        )

    coordinator.unbind_context()
    assert coordinator.selection is None
    with pytest.raises(RuntimeError, match="not bound"):
        coordinator.select_timeline_frame(context, 2)

    rebound = coordinator.bind_context(
        replace(context, project_ref="project-b", project_revision=3),
        run_id="",
    )
    assert rebound.revision == 0
    assert rebound.run_id == ""


def test_capture_and_cv_adapters_freeze_exact_scope_before_activation():
    frozen_calls = []

    def freeze(start, end):
        frozen_calls.append((start, end))
        return TemporalInputSnapshot(
            f"snapshot-{len(frozen_calls)}",
            (),
            "timeline-a",
            4,
        )

    source = CaptureSequenceContextAdapter(
        project_ref=lambda: "project-a",
        project_revision=lambda: 2,
        timeline_state=lambda: {
            "frame_count": 6,
            "source_generation": 0,
            "current_frame": 2,
            "timeline_id": "timeline-a",
            "timeline_revision": 4,
        },
        frame_count=lambda: 0,
        current_frame=lambda: 0,
        freeze_range=freeze,
    )
    context = source.read_context(SequenceScope(1, 4, 2))
    activated = []
    authored_states = []
    adapter = SequenceCVAuthoringAdapter(
        source,
        activated.append,
        authoring_state_sink=authored_states.append,
    )
    method = project_temporal_providers(
        (_descriptor("flow", "estimate_optical_flow"),)
    )[0]

    request = adapter.open_in_cv(context, method)

    assert frozen_calls == [(1, 4)]
    assert request.source_snapshot_ref == "snapshot-1"
    assert request.project_revision == 2
    assert request.summary["frame_pair"] == (1, 2)
    assert request.summary["active_input"]["kind"] == "pair"
    assert request.summary["active_input"]["anchor_role"] == "target"
    assert len(activated) == 1
    assert activated[0].request == request
    assert activated[0].input_snapshot.snapshot_id == "snapshot-1"

    state = build_sequence_authoring_state(
        request,
        activated[0].input_snapshot,
        authoring_revision=1,
        parameter_revision=3,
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
    adapter.accept_authoring_state(state)

    assert adapter.current_authoring_state == state
    assert authored_states == [state]
    with pytest.raises(RuntimeError, match="Out-of-order"):
        adapter.accept_authoring_state(state)


def test_view_model_projects_exact_authoring_state_into_method_card():
    context = _context()
    snapshot = TemporalInputSnapshot(
        "snapshot-authored",
        (),
        context.timeline_id,
        context.timeline_revision,
    )
    model = SequenceWorkspaceViewModel(
        lambda: (_descriptor("flow", "estimate_optical_flow"),),
        SequenceResultQueryAdapter(_RunQuery()),
    )
    source = CaptureSequenceContextAdapter(
            project_ref=lambda: context.project_ref,
            project_revision=lambda: context.project_revision,
            timeline_state=lambda: {
                "frame_count": context.source_frame_count,
                "source_generation": 0,
                "current_frame": context.scope.anchor_frame,
                "timeline_id": context.timeline_id,
                "timeline_revision": context.timeline_revision,
            },
            frame_count=lambda: context.source_frame_count,
            current_frame=lambda: context.scope.anchor_frame,
            freeze_range=lambda _start, _end: snapshot,
    )
    context = source.read_context(context.scope)
    model.refresh(context)
    request = SequenceCVAuthoringAdapter(
        source,
        lambda _handoff: None,
    ).open_in_cv(context, model.selected_method)
    state = build_sequence_authoring_state(
        request,
        snapshot,
        authoring_revision=7,
        parameter_revision=4,
        params={"levels": 3},
        capability_plan={
            "ready": False,
            "reason_code": "sequence_preview_unsupported",
            "issue_codes": ("sequence_preview_unsupported",),
        },
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )

    projected = model.apply_authoring_state(state)
    card = projected.methods[0]

    assert card.authoring_revision == 7
    assert card.parameter_revision == 4
    assert card.recipe_digest == state.recipe_digest
    assert card.capability_ready is False
    assert card.capability_issue_codes == (
        "sequence_preview_unsupported",
    )
    refreshed = model.refresh(context)
    assert refreshed.methods[0].recipe_digest == state.recipe_digest
    assert refreshed.methods[0].authoring_revision == 7
    model.refresh(_context(timeline_revision=5))
    with pytest.raises(RuntimeError, match="stale context"):
        model.apply_authoring_state(state)
