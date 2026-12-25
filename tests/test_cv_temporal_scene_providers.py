from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.providers import (
    TemporalProviderUnavailableError, build_default_temporal_provider_registry,
)
from screen_selector.cv.sequences.adapters.output_presentation import (
    build_sequence_output_presentation,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceInputPattern,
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
from screen_selector.cv.temporal.processors.scene_boundary import (
    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
    NATIVE_SCENE_BOUNDARY_UNITS,
    NativeSceneDifferenceProcessor,
    PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
    PYSCENEDETECT_BOUNDARY_UNITS,
    PySceneDetectContentProcessor,
    SCENE_BOUNDARY_CLOCK_DOMAIN,
    SCENE_BOUNDARY_COORDINATE_SPACE,
)


def _packet(sequence, value):
    return DecodedFramePacket(
        sequence, SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        None, np.full((8, 8, 3), value, np.uint8), "BGR",
    )


def test_native_scene_difference_emits_real_boundary_score():
    processor = NativeSceneDifferenceProcessor()
    processor.open(TemporalExecutionContext("run", {"threshold": 0.2, "minimum_gap": 1}))

    first = processor.process(_packet(0, 0))
    cut = processor.process(_packet(1, 255))

    assert first.empty is False
    assert cut.empty is False
    assert cut.payload["boundary"] is True
    assert cut.payload["score"] == 1.0
    for observation in (first, cut):
        assert observation.payload["schema_version"] == (
            NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION
        )
        assert observation.payload["coordinate_space"] == (
            SCENE_BOUNDARY_COORDINATE_SPACE
        )
        assert observation.payload["clock_domain"] == (
            SCENE_BOUNDARY_CLOCK_DOMAIN
        )
        assert observation.payload["units"] == NATIVE_SCENE_BOUNDARY_UNITS
    processor.close("completed")


def test_native_scene_boundary_projects_as_typed_stateful_score_series():
    registry = build_default_temporal_provider_registry()
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id == NativeSceneDifferenceProcessor.processor_id
    )
    card = project_temporal_providers((descriptor,))[0]
    schema = registry.resolve_output_schema(
        descriptor.provider_id,
        "scene_boundary",
    )
    assert schema is not None
    assert card.input_pattern is SequenceInputPattern.STATEFUL_STREAM
    assert card.input_policy is not None
    assert schema.schema_version == NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION
    assert schema.fields[0].unit == NATIVE_SCENE_BOUNDARY_UNITS["score"]

    processor = registry.create(descriptor.provider_id)
    assert processor.execution_provenance["output_schemas"] == [
        schema.to_dict()
    ]
    processor.open(
        TemporalExecutionContext(
            "run",
            {"threshold": 0.2, "minimum_gap": 1},
        )
    )
    observations = (
        processor.process(_packet(0, 0)),
        processor.process(_packet(1, 255)),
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
    assert presentation.view_kind is SequenceOutputViewKind.PLOT
    assert len(presentation.rows) == 1
    assert presentation.rows[0].selected is True
    assert len(presentation.series) == 1
    assert presentation.series[0].path == "score"
    assert presentation.series[0].unit == "ratio"
    assert [
        (point.timeline_frame_index, point.value, point.selected)
        for point in presentation.series[0].points
    ] == [(0, 0.0, False), (1, 1.0, True)]


def test_pyscenedetect_is_explicitly_available_or_typed_unavailable():
    registry = build_default_temporal_provider_registry()
    descriptor = next(
        item for item in registry.descriptors()
        if item.provider_id == PySceneDetectContentProcessor.processor_id
    )
    schema = registry.resolve_output_schema(
        descriptor.provider_id,
        "scene_boundary",
    )
    assert schema is not None
    assert schema.schema_version == PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION
    assert schema.fields[0].unit == PYSCENEDETECT_BOUNDARY_UNITS["score"]

    if descriptor.available:
        processor = registry.create(descriptor.provider_id)
        assert processor.execution_provenance["implementation_id"] == "pyscenedetect.native"
        processor.open(TemporalExecutionContext("scene", {"threshold": 1, "minimum_gap": 1, "fps": 30}))
        processor.process(_packet(0, 0))
        cut = processor.process(_packet(1, 255))
        processor.close("completed")
        assert cut.payload["algorithm"] == "pyscenedetect.content"
        assert cut.payload["score"] > 0
    else:
        with pytest.raises(TemporalProviderUnavailableError) as caught:
            registry.create(descriptor.provider_id)
        assert caught.value.code == "backend_missing_dependency"
        assert caught.value.repair_action == "install_runtime_profile:pyscenedetect"
