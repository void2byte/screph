from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.providers import (
    TemporalProviderDescriptor,
    TemporalProviderRegistry,
    build_default_temporal_provider_registry,
    build_temporal_provider_registry,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.temporal import (
    TemporalExecutionContext,
    TemporalProviderCapabilityUnavailable,
    TemporalResetSemantics,
    TemporalSeedKind,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalPresentationKind,
)
from screen_selector.cv.temporal.processors.motion import MotionMog2Processor
from screen_selector.cv.temporal.processors.optical_flow import (
    FarnebackOpticalFlowProcessor,
)
from screen_selector.cv.temporal.processors.tracker_mil import (
    TRACK_OBSERVATION_CLOCK_DOMAIN,
    TRACK_OBSERVATION_COORDINATE_SPACE,
    TRACK_OBSERVATION_SCHEMA_VERSION,
    TRACK_OBSERVATION_UNITS,
    TrackerMilProcessor,
)
from screen_selector.cv.temporal.processors.tracker_opencv import TrackerCsrtProcessor, TrackerKcfProcessor
from screen_selector.cv.temporal.processors.uav_stabilization import UavSparseStabilizationProcessor
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
)
from screen_selector.cv.providers import TemporalProviderUnavailableError
from screen_selector.cv.sequences.adapters.output_presentation import (
    build_sequence_output_presentation,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceOutputViewKind,
    SequencePresentationStatus,
    SequenceScope,
)
from screen_selector.cv.sequences.input_focus import (
    resolve_sequence_active_input,
)
from screen_selector.cv.sequences.profile_projection import (
    project_temporal_providers,
)


def _packet(sequence, image):
    return DecodedFramePacket(
        sequence,
        SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        None,
        image,
        "BGR",
    )


def test_default_registry_requires_explicit_provider_identity():
    registry = build_default_temporal_provider_registry()

    assert UavSparseStabilizationProcessor.processor_id not in {
        item.provider_id for item in registry.descriptors()
    }
    processor = registry.create(MotionMog2Processor.processor_id)

    assert isinstance(processor, MotionMog2Processor)
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == MotionMog2Processor.processor_id
    )
    assert {param.name for param in descriptor.params} == {
        "history",
        "var_threshold",
        "minimum_area",
        "morphology_kernel",
        "detect_shadows",
        "reference_frames",
    }
    assert descriptor.method_id == "detect_motion"
    assert processor.execution_provenance["algorithm_id"] == "opencv.mog2"
    assert processor.execution_provenance["dependency_versions"]["opencv"]
    assert processor.execution_provenance["target"] == "cpu"
    with pytest.raises(LookupError, match="Unknown"):
        registry.create("missing")


def test_tracker_provider_contract_requires_bbox_and_fail_on_gap():
    descriptor = build_default_temporal_provider_registry().descriptor(
        TrackerMilProcessor.processor_id
    )
    contract = replace(
        descriptor.capability,
        ready=True,
        issue_code="",
        message="",
        repair_action="",
    )

    assert contract.method_id == "track_single_bbox"
    assert contract.required_seed_kinds == (TemporalSeedKind.BBOX,)
    assert contract.reset_semantics is TemporalResetSemantics.FAIL_ON_GAP
    assert contract.supported_gap_policies == ("fail",)
    assert contract.output_kinds == ("track_observation",)
    with pytest.raises(TemporalProviderCapabilityUnavailable) as error:
        contract.validate_request(
            params={},
            gap_policy="fail",
            direction="forward",
            scope="offline_range",
        )
    assert error.value.issue_code == "temporal_provider_seed_required"


def test_general_temporal_composition_includes_frame_only_camera_motion():
    general = build_temporal_provider_registry(AppMode.GENERAL)
    uav = build_temporal_provider_registry(AppMode.UAV)

    assert UavSparseStabilizationProcessor.processor_id in {
        item.provider_id for item in general.descriptors()
    }
    assert UavSparseStabilizationProcessor.processor_id in {
        item.provider_id for item in uav.descriptors()
    }
    assert (
        CalibratedMonocularVisualOdometryProcessor.processor_id
        in {
            item.provider_id for item in general.descriptors()
        }
    )
    assert (
        CalibratedMonocularVisualOdometryProcessor.processor_id
        in {
            item.provider_id for item in uav.descriptors()
        }
    )

    visual_odometry = next(
        item
        for item in general.descriptors()
        if item.provider_id
        == CalibratedMonocularVisualOdometryProcessor.processor_id
    )
    stabilization = next(
        item
        for item in general.descriptors()
        if item.provider_id == UavSparseStabilizationProcessor.processor_id
    )
    assert stabilization.sequence_default_execution_supported is True
    assert visual_odometry.sequence_default_execution_supported is False
    assert visual_odometry.sequence_default_execution_issue_codes == (
        "sequence_camera_calibration_required",
    )


def test_declared_sequence_defaults_are_accepted_by_their_provider_owner():
    registry = build_temporal_provider_registry(AppMode.GENERAL)

    for descriptor in registry.descriptors():
        if not (
            descriptor.available
            and descriptor.sequence_default_execution_supported
        ):
            continue
        defaults = {
            parameter.name: parameter.default
            for parameter in descriptor.params
        }

        normalized = registry.normalize_params(
            descriptor.provider_id,
            defaults,
        )
        assert isinstance(normalized, dict)
        assert set(defaults).issubset(normalized)


def test_farneback_persists_exact_pair_plot_schema_in_provenance():
    registry = build_default_temporal_provider_registry()
    schema = registry.resolve_output_schema(
        FarnebackOpticalFlowProcessor.processor_id,
        "optical_flow_metric",
    )

    assert schema is not None
    assert schema.alignment is TemporalOutputAlignment.PAIR
    assert schema.preferred_presentation is TemporalPresentationKind.PLOT
    assert schema.presentation_kinds == (
        TemporalPresentationKind.TABLE,
        TemporalPresentationKind.PLOT,
    )
    assert schema.coordinate_space == "source_image_px"
    assert schema.clock_domain == "timeline_frame"
    assert schema.transform_2d is None
    assert {
        item.path: item.unit for item in schema.fields
    } == {
        "mean_magnitude": "px/frame",
        "max_magnitude": "px/frame",
        "active_ratio": "ratio",
        "mean_angle_radians": "rad",
        "warmup": "",
    }
    processor = registry.create(
        FarnebackOpticalFlowProcessor.processor_id
    )
    assert processor.execution_provenance["output_schemas"] == [
        schema.to_dict()
    ]
    processor.open(TemporalExecutionContext("run_flow_schema", {}))
    warmup = processor.process(
        _packet(0, np.zeros((12, 12, 3), np.uint8))
    )
    measured = processor.process(
        _packet(1, np.zeros((12, 12, 3), np.uint8))
    )
    required_paths = {
        item.path for item in schema.fields if item.required
    }
    assert required_paths <= set(warmup.payload)
    assert required_paths <= set(measured.payload)
    processor.close("completed")
    assert (
        registry.resolve_output_schema(
            FarnebackOpticalFlowProcessor.processor_id,
            "unknown",
        )
        is None
    )


def test_uav_provider_persists_exact_image_trajectory_schema():
    registry = build_temporal_provider_registry(AppMode.UAV)
    schema = registry.resolve_output_schema(
        UavSparseStabilizationProcessor.processor_id,
        "uav_stabilization_transform",
    )

    assert schema is not None
    assert schema.alignment is TemporalOutputAlignment.FRAME
    assert (
        schema.preferred_presentation
        is TemporalPresentationKind.TRAJECTORY
    )
    assert schema.trajectory_kind == "image_2d"
    assert schema.coordinate_space == "frame_px"
    assert schema.clock_domain == "timeline_frame"
    assert schema.transform_2d is not None
    assert schema.transform_2d.to_dict() == {
        "path": "raw_path_transform",
        "transform_kind": "image_2d",
        "model": "similarity",
        "direction": "source_to_target",
        "source_space": "frame_px",
        "target_space": "frame_px",
        "translation_unit": "px",
        "rotation_unit": "rad",
        "frame_convention": "origin_frame_to_current_frame",
    }
    assert {
        item.role: item.unit for item in schema.fields
    }["trajectory_x"] == "px"
    processor = registry.create(
        UavSparseStabilizationProcessor.processor_id
    )
    assert processor.execution_provenance["output_schemas"] == [
        schema.to_dict()
    ]
    processor.open(TemporalExecutionContext("run_uav_schema", {}))
    observation = processor.process(
        _packet(0, np.zeros((12, 12, 3), np.uint8))
    )
    sample = observation.payload["image_trajectory_sample"]
    assert sample == {
        "schema_version": (
            "screph.image_transform_trajectory_sample_2d.v1"
        ),
        "trajectory_kind": "image_2d",
        "coordinate_space": "frame_px",
        "units": "px",
        "frame_convention": "origin_frame_to_current_frame",
        "x": 0.0,
        "y": 0.0,
        "valid": True,
    }
    transform = FrameTransform2D.from_data(
        observation.payload["raw_path_transform"]
    )
    assert transform.model == schema.transform_2d.model
    assert transform.direction == schema.transform_2d.direction
    assert transform.source_space == schema.transform_2d.source_space
    assert transform.target_space == schema.transform_2d.target_space
    assert transform.target_frame_ref == observation.source_frame_ref.to_dict()
    processor.close("completed")


def test_uav_visual_odometry_persists_exact_pose_schema():
    registry = build_temporal_provider_registry(AppMode.UAV)
    schema = registry.resolve_output_schema(
        CalibratedMonocularVisualOdometryProcessor.processor_id,
        "camera_pose_se3",
    )

    assert schema is not None
    assert schema.alignment is TemporalOutputAlignment.FRAME
    assert (
        schema.preferred_presentation
        is TemporalPresentationKind.TRAJECTORY
    )
    assert schema.trajectory_kind == "camera_pose_plan_view"
    assert schema.coordinate_space == "vo_origin_frame"
    assert schema.clock_domain == "timeline_frame"
    assert schema.calibration_required is True
    assert schema.transform_2d is None
    assert schema.pose_3d is not None
    assert schema.pose_3d.to_dict() == {
        "path": "camera_pose",
        "pose_kind": "camera_pose_se3",
        "direction": "current_camera_to_origin_camera",
        "source_space": "camera_frame",
        "target_space": "vo_origin_frame",
        "translation_unit": "unit_step",
        "rotation_unit": "rad",
        "scale_status": "unit_step_unscaled",
        "frame_convention": (
            "current_camera_to_segment_origin_camera"
        ),
        "trajectory_x_axis": "x",
        "trajectory_y_axis": "z",
    }
    assert {
        item.role: item.unit for item in schema.fields
    }["trajectory_x"] == "unit_step"
    processor = registry.create(
        CalibratedMonocularVisualOdometryProcessor.processor_id
    )
    assert processor.execution_provenance["output_schemas"] == [
        schema.to_dict()
    ]
    with pytest.raises(ValueError, match="explicit calibration"):
        processor.open(TemporalExecutionContext("unconfigured-vo", {}))


def test_unavailable_provider_never_falls_back():
    registry = TemporalProviderRegistry()
    template = build_default_temporal_provider_registry().descriptor(
        MotionMog2Processor.processor_id
    )
    registry.register(
        TemporalProviderDescriptor(
            "optional.tracker",
            "Optional tracker",
            replace(
                template.capability,
                ready=False,
                issue_code="temporal_provider_dependency_missing",
                message="dependency missing",
                repair_action="install optional tracker runtime",
            ),
        ),
        None,
    )

    with pytest.raises(RuntimeError, match="dependency missing"):
        registry.create("optional.tracker")


def test_contrib_trackers_are_separate_algorithms_and_never_fallback_to_mil():
    registry = build_default_temporal_provider_registry()
    descriptors = {item.provider_id: item for item in registry.descriptors()}
    for processor_id, algorithm in (
        (TrackerCsrtProcessor.processor_id, "opencv.csrt"),
        (TrackerKcfProcessor.processor_id, "opencv.kcf"),
    ):
        descriptor = descriptors[processor_id]
        assert descriptor.method_id == "track_single_bbox"
        assert descriptor.algorithm_id == algorithm
        if not descriptor.available:
            with pytest.raises(TemporalProviderUnavailableError) as caught:
                registry.create(processor_id)
            assert caught.value.repair_action == "install_runtime_profile:opencv-contrib-tracking"


def test_mog2_motion_processor_returns_typed_empty_and_motion_observations():
    processor = MotionMog2Processor()
    processor.open(
        TemporalExecutionContext(
            "run_motion",
            {
                "history": 10,
                "var_threshold": 8,
                "minimum_area": 2,
                "morphology_kernel": 1,
            },
        )
    )
    background = np.zeros((20, 20, 3), np.uint8)
    processor.process(_packet(0, background))
    processor.process(_packet(1, background))
    changed = background.copy()
    changed[5:12, 6:14] = 255

    observations = processor.process(_packet(2, changed))
    observation = next(
        item
        for item in observations
        if item.output_kind == "motion_regions"
    )
    metric = next(
        item
        for item in observations
        if item.output_kind == "motion_metric"
    )

    assert observation.output_kind == "motion_regions"
    assert observation.payload["moving_pixels"] > 0
    assert observation.payload["regions"]
    assert metric.empty is False
    assert metric.payload["motion_ratio"] > 0
    processor.close("completed")


def test_mil_tracker_emits_logical_track_observations(monkeypatch):
    class _Tracker:
        def init(self, image, bbox):
            self.bbox = bbox
            return True

        def update(self, image):
            return True, (2.0, 3.0, 8.0, 9.0)

    monkeypatch.setattr("cv2.TrackerMIL_create", lambda: _Tracker())
    processor = TrackerMilProcessor()
    processor.open(
        TemporalExecutionContext(
            "run_tracker",
            {
                "seed_bbox": [1.2, 2.4, 8.1, 9.3],
                "track_id": "object_a",
            },
        )
    )

    visible = np.zeros((20, 20, 3), np.uint8)
    visible[2:11, 1:9] = 255
    first = processor.process(_packet(0, visible))
    absent = np.zeros_like(visible)
    second = processor.process(_packet(1, absent))
    # Independent pixel evidence rules out the object even though update() succeeded.
    assert not np.any(absent) and np.any(visible)

    assert processor._tracker.bbox == (1, 2, 8, 9)
    assert first.payload["track_id"] == "object_a"
    assert first.payload["keyframe"] is True
    assert first.payload["schema_version"] == TRACK_OBSERVATION_SCHEMA_VERSION
    assert first.payload["coordinate_space"] == (
        TRACK_OBSERVATION_COORDINATE_SPACE
    )
    assert first.payload["clock_domain"] == TRACK_OBSERVATION_CLOCK_DOMAIN
    assert first.payload["units"] == TRACK_OBSERVATION_UNITS
    assert second.payload["bbox"] == [2.0, 3.0, 8.0, 9.0]
    assert second.payload["state"] == "tracked"
    assert second.payload["update_ok"] is True
    assert "update_ok" not in first.payload
    assert all("confidence" not in item.payload for item in (first, second))
    from screen_selector.cv.temporal.candidate_apply import _temporal_track_observation
    from screen_selector.selector.domain.temporal_markup import TemporalTrackObservation

    item = SimpleNamespace(sequence_number=1, source_frame_ref=second.source_frame_ref,
                           payload={**second.payload, "bbox_coordinate_contract": {
                               "space": "source_image_px", "units": "px", "origin": "top_left",
                               "image_size_px": {"width": 20, "height": 20}}})
    observation = _temporal_track_observation(item, expected_refs={1: second.source_frame_ref})
    assert TemporalTrackObservation.from_dict(observation.to_dict()).confidence is None


def test_contrib_tracker_passes_integer_seed_bbox_to_opencv(monkeypatch):
    class _Tracker:
        def init(self, image, bbox):
            self.bbox = bbox
            return True

        def update(self, image):
            return True, self.bbox

    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.tracker_opencv."
        "opencv_tracker_factory",
        lambda _algorithm: _Tracker,
    )
    processor = TrackerCsrtProcessor()
    processor.open(
        TemporalExecutionContext(
            "run-contrib-tracker",
            {"seed_bbox": [1.2, 2.4, 8.1, 9.3]},
        )
    )

    processor.process(_packet(0, np.zeros((20, 20, 3), np.uint8)))

    assert processor._tracker.bbox == (1, 2, 8, 9)


def test_opencv_trackers_share_exact_sequence_output_schema():
    registry = build_default_temporal_provider_registry()
    provider_ids = {
        TrackerMilProcessor.processor_id,
        TrackerCsrtProcessor.processor_id,
        TrackerKcfProcessor.processor_id,
    }
    for descriptor in registry.descriptors():
        if descriptor.provider_id not in provider_ids:
            continue
        assert len(descriptor.output_schemas) == 1
        schema = descriptor.output_schemas[0]
        assert schema.output_kind == "track_observation"
        assert schema.schema_version == TRACK_OBSERVATION_SCHEMA_VERSION
        assert schema.coordinate_space == TRACK_OBSERVATION_COORDINATE_SPACE
        assert schema.clock_domain == TRACK_OBSERVATION_CLOCK_DOMAIN
        assert schema.preferred_presentation is TemporalPresentationKind.TABLE
        assert schema.presentation_kinds == (
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.CANVAS,
        )


def test_mil_track_observation_reaches_typed_sequence_table(monkeypatch):
    class _Tracker:
        def init(self, image, bbox):
            return True

        def update(self, image):
            return True, (2.0, 3.0, 8.0, 9.0)

    monkeypatch.setattr("cv2.TrackerMIL_create", lambda: _Tracker())
    registry = build_default_temporal_provider_registry()
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == TrackerMilProcessor.processor_id
    )
    schema = descriptor.output_schemas[0]
    card = project_temporal_providers((descriptor,))[0]
    assert card.input_policy is not None
    processor = registry.create(descriptor.provider_id)
    processor.open(
        TemporalExecutionContext(
            "track-table",
            {"seed_bbox": [1, 2, 8, 9], "track_id": "object_a"},
        )
    )
    observations = (
        processor.process(_packet(0, np.zeros((20, 20, 3), np.uint8))),
        processor.process(_packet(1, np.zeros((20, 20, 3), np.uint8))),
    )
    processor.close("completed")
    projections = tuple(
        SimpleNamespace(
            timeline_frame_index=index,
            sequence_number=index,
            observations=(observation,),
            issue_codes=(),
        )
        for index, observation in enumerate(observations)
    )
    context = SequenceContext(
        project_ref="project-a",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=1,
        source_frame_count=2,
        scope=SequenceScope(0, 1, 1),
        context_revision=1,
    )
    active = resolve_sequence_active_input(context, card.input_policy)
    assert active is not None
    presentation = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=(projections[1],),
        fallback_anchor=1,
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.view_kind is SequenceOutputViewKind.TABLE
    assert presentation.rows[0].selected is True
    values = dict(zip((field.path for field in schema.fields), presentation.rows[0].values))
    assert values["track_id"] == "object_a" and values["state"] == "tracked"
    assert values["confidence"] is None
    assert values["update_ok"] is True and values["keyframe"] is False
