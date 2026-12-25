from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.providers import build_default_temporal_provider_registry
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
from screen_selector.cv.temporal import TemporalExecutionContext
from screen_selector.cv.temporal.processors.activity_event import (
    ACTIVITY_EVENT_CLOCK_DOMAIN,
    ACTIVITY_EVENT_COORDINATE_SPACE,
    ACTIVITY_EVENT_SCHEMA_VERSION,
    ACTIVITY_EVENT_UNITS,
    ActivityEventProcessor,
)
from screen_selector.cv.temporal.processors.optical_flow import (
    FARNEBACK_OPTICAL_FLOW_CLOCK_DOMAIN,
    FARNEBACK_OPTICAL_FLOW_COORDINATE_SPACE,
    FARNEBACK_OPTICAL_FLOW_SCHEMA_VERSION,
    FARNEBACK_OPTICAL_FLOW_UNITS,
    FarnebackOpticalFlowProcessor,
)
from screen_selector.cv.temporal.processors.motion import (
    MOG2_MOTION_METRIC_SCHEMA_VERSION,
    MOG2_MOTION_METRIC_UNITS,
    MOG2_MOTION_REGIONS_SCHEMA_VERSION,
    MOG2_MOTION_REGIONS_UNITS,
    MotionMog2Processor,
)


def _packet(sequence, image):
    return DecodedFramePacket(
        sequence,
        SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        None,
        image,
        "BGR",
    )


def test_farneback_provider_emits_warmup_then_motion_metric():
    processor = FarnebackOpticalFlowProcessor()
    processor.open(
        TemporalExecutionContext(
            "flow",
            {"magnitude_threshold": 0.01, "window_size": 9, "grid_step": 8},
        )
    )
    first = np.zeros((32, 32, 3), np.uint8)
    first[8:16, 8:16] = 255
    second = np.zeros_like(first)
    second[8:16, 12:20] = 255

    warmup = processor.process(_packet(0, first))
    metric = processor.process(_packet(1, second))

    assert warmup.payload["warmup"] is True
    assert metric.output_kind == "optical_flow_metric"
    for observation in (warmup, metric):
        assert observation.payload["schema_version"] == (
            FARNEBACK_OPTICAL_FLOW_SCHEMA_VERSION
        )
        assert observation.payload["coordinate_space"] == (
            FARNEBACK_OPTICAL_FLOW_COORDINATE_SPACE
        )
        assert observation.payload["clock_domain"] == (
            FARNEBACK_OPTICAL_FLOW_CLOCK_DOMAIN
        )
        assert observation.payload["units"] == (
            FARNEBACK_OPTICAL_FLOW_UNITS
        )
    assert metric.payload["max_magnitude"] > 0
    assert metric.payload["active_ratio"] > 0
    assert metric.payload["vectors"]


def test_activity_provider_emits_begin_active_and_end_states():
    processor = ActivityEventProcessor()
    processor.open(
        TemporalExecutionContext(
            "events",
            {"pixel_threshold": 5, "active_ratio": 0.05, "minimum_frames": 1},
        )
    )
    base = np.zeros((20, 20, 3), np.uint8)
    changed = np.full_like(base, 255)

    observations = [
        processor.process(_packet(0, base)),
        processor.process(_packet(1, changed)),
        processor.process(_packet(2, base)),
        processor.process(_packet(3, base)),
    ]

    assert [item.payload["state"] for item in observations] == [
        "inactive",
        "begin",
        "active",
        "end",
    ]
    for observation in observations:
        assert observation.payload["schema_version"] == (
            ACTIVITY_EVENT_SCHEMA_VERSION
        )
        assert observation.payload["coordinate_space"] == (
            ACTIVITY_EVENT_COORDINATE_SPACE
        )
        assert observation.payload["clock_domain"] == (
            ACTIVITY_EVENT_CLOCK_DOMAIN
        )
        assert observation.payload["units"] == ACTIVITY_EVENT_UNITS


def test_motion_roi_exclusion_and_reference_learning_are_explicit():
    processor = MotionMog2Processor()
    processor.open(
        TemporalExecutionContext(
            "motion",
            {
                "history": 5, "minimum_area": 1, "morphology_kernel": 1,
                "reference_frames": 1, "analysis_roi": [0, 0, 10, 20],
                "exclusion_masks": [[0, 0, 4, 20]],
            },
        )
    )
    base = np.zeros((20, 20, 3), np.uint8)
    warmup_regions, warmup_metric = processor.process(_packet(0, base))
    changed = base.copy()
    changed[:, :4] = 255
    excluded_regions, excluded_metric = processor.process(
        _packet(1, changed)
    )
    changed[:, 6:9] = 255
    included_regions, included_metric = processor.process(
        _packet(2, changed)
    )

    assert warmup_regions.payload["warmup"] is True
    assert warmup_metric.empty is True
    assert excluded_regions.payload["regions"] == []
    assert excluded_metric.empty is False
    assert all(
        region["bbox"][0] < 10
        for region in included_regions.payload["regions"]
    )
    assert included_metric.payload["motion_ratio"] > 0
    processor.close("completed")


def test_mog2_registry_exposes_dual_typed_metric_and_region_outputs():
    registry = build_default_temporal_provider_registry()
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == MotionMog2Processor.processor_id
    )
    schemas = {
        item.output_kind: item
        for item in descriptor.output_schemas
    }

    assert descriptor.output_kinds == ("motion_metric", "motion_regions")
    assert set(schemas) == {"motion_metric", "motion_regions"}
    assert schemas["motion_metric"].schema_version == (
        MOG2_MOTION_METRIC_SCHEMA_VERSION
    )
    assert schemas["motion_metric"].preferred_presentation.value == "plot"
    assert schemas["motion_metric"].fields[0].unit == (
        MOG2_MOTION_METRIC_UNITS["motion_ratio"]
    )
    assert schemas["motion_regions"].schema_version == (
        MOG2_MOTION_REGIONS_SCHEMA_VERSION
    )
    assert schemas["motion_regions"].preferred_presentation.value == "table"
    assert schemas["motion_regions"].fields[0].unit == (
        MOG2_MOTION_REGIONS_UNITS["region_count"]
    )
    processor = registry.create(descriptor.provider_id)
    assert processor.execution_provenance["output_schemas"] == [
        schemas["motion_metric"].to_dict(),
        schemas["motion_regions"].to_dict(),
    ]


def test_mog2_metric_reaches_bounded_sequence_plot():
    registry = build_default_temporal_provider_registry()
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == MotionMog2Processor.processor_id
    )
    schema = next(
        item
        for item in descriptor.output_schemas
        if item.output_kind == "motion_metric"
    )
    card = project_temporal_providers((descriptor,))[0]
    assert card.input_policy is not None

    processor = registry.create(descriptor.provider_id)
    processor.open(
        TemporalExecutionContext(
            "motion-plot",
            {
                "history": 5,
                "minimum_area": 1,
                "morphology_kernel": 1,
            },
        )
    )
    base = np.zeros((20, 20, 3), np.uint8)
    changed = base.copy()
    changed[5:12, 6:14] = 255
    metric_observations = []
    for sequence, image in ((0, base), (1, base), (2, changed)):
        observations = processor.process(_packet(sequence, image))
        metric_observations.append(
            next(
                item
                for item in observations
                if item.output_kind == "motion_metric"
            )
        )
    processor.close("completed")
    projections = tuple(
        SimpleNamespace(
            timeline_frame_index=index,
            sequence_number=index,
            observations=(observation,),
            issue_codes=(),
        )
        for index, observation in enumerate(metric_observations)
    )
    context = SequenceContext(
        project_ref="project-a",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=1,
        source_frame_count=3,
        scope=SequenceScope(0, 2, 2),
        context_revision=1,
    )
    active = resolve_sequence_active_input(context, card.input_policy)
    assert active is not None
    presentation = build_sequence_output_presentation(
        schema,
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=(projections[2],),
        fallback_anchor=2,
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.view_kind is SequenceOutputViewKind.PLOT
    assert presentation.series[0].path == "motion_ratio"
    assert presentation.series[0].unit == "ratio"
    assert presentation.series[0].points[-1].selected is True
    assert presentation.series[0].points[-1].value > 0
