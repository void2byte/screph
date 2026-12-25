from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.variant_lab.contracts import CVFrozenInput, CVVariantCase
from screen_selector.cv.variant_lab.execution import execute_case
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
    default_sequence_input_policy,
    resolve_sequence_active_input,
)
from screen_selector.cv.temporal import TemporalExecutionContext
from screen_selector.cv.temporal.processors.frame_pipeline import (
    FramePipelineTemporalProcessor,
)
from screen_selector.cv.temporal.output_schema import TemporalOutputSchema


def _packet():
    return DecodedFramePacket(
        0,
        SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        None,
        np.full((4, 5, 3), 100, np.uint8),
        "BGR",
    )


def test_headless_frame_pipeline_runs_explicit_compatible_step():
    processor = FramePipelineTemporalProcessor(
        PipelineSpec(
            steps=[
                StepSpec(
                    "gray",
                    "preprocess_grayscale",
                    params={"keep_channels": True},
                )
            ],
            metadata={"id": "gray"},
        )
    )
    processor.open(TemporalExecutionContext("run"))

    observation = processor.process(_packet())

    assert observation.output_kind == "frame_pipeline_result"
    assert observation.payload["trace_steps"] == 1
    assert observation.payload["status"] == "ok"
    processor.close("completed")


def test_headless_frame_pipeline_summary_reaches_sequence_table():
    processor = FramePipelineTemporalProcessor(
        PipelineSpec(
            steps=[
                StepSpec(
                    "gray",
                    "preprocess_grayscale",
                    params={"keep_channels": True},
                )
            ],
            metadata={"id": "gray"},
        )
    )
    processor.open(TemporalExecutionContext("run"))
    observations = (
        processor.process(_packet()),
        processor.process(
            DecodedFramePacket(
                1,
                SourceFrameRef(
                    "asset",
                    "revision",
                    source_frame_ordinal=1,
                ),
                None,
                np.full((4, 5, 3), 120, np.uint8),
                "BGR",
            )
        ),
    )
    processor.close("completed")
    schema = processor.execution_provenance["output_schemas"][0]
    assert schema["schema_version"] == (
        "screph.temporal.frame_pipeline_result.summary.v1"
    )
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
    active = resolve_sequence_active_input(
        context,
        default_sequence_input_policy(SequenceInputPattern.INDEPENDENT_FRAME),
    )
    assert active is not None
    presentation = build_sequence_output_presentation(
        TemporalOutputSchema.from_mapping(schema),
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=(projections[1],),
        fallback_anchor=1,
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.view_kind is SequenceOutputViewKind.TABLE
    assert presentation.rows[0].selected is True
    assert presentation.rows[0].values[0] == "ok"


def test_headless_frame_pipeline_blocks_method_without_capability():
    processor = FramePipelineTemporalProcessor(
        PipelineSpec(steps=[StepSpec("clusters", "kmeans_mask")])
    )

    with pytest.raises(ValueError, match="not headless-compatible"):
        processor.open(TemporalExecutionContext("run"))


@pytest.mark.parametrize("detector", ["canny", "hsv_mask", "adaptive_threshold", "contours_detect"])
def test_sequence_and_variant_lab_use_the_same_frozen_frame_pipeline(detector):
    steps = [StepSpec("gamma", "preprocess_gamma", params={"gamma": 0.8})]
    if detector == "hsv_mask":
        steps += [
            StepSpec("detector", detector, params={"v_min": 128}),
            StepSpec("invert", "invert_mask"),
            StepSpec("morph", "morph", params={"open_k": 3}),
            StepSpec("apply", "apply_mask_to_image"),
            StepSpec("contours", "extract_contours", params={"area_min": 4}),
        ]
    else:
        steps.append(StepSpec("detector", detector))
    spec = PipelineSpec(steps=steps)
    case = CVVariantCase.capture("frozen CPU variant", spec, pipeline_spec_to_graph_spec(spec))
    # Sequence consumes the selected serialized variant, including materialized defaults.
    spec = case.linear_spec()
    processor = FramePipelineTemporalProcessor(spec)
    processor.open(TemporalExecutionContext("sequence"))
    plan_identity = processor.execution_provenance["frame_pipeline"]["compiled_plan_digest"]

    # A later edit of the authoring object must not alter this running variant.
    spec.steps[0].enabled = False
    spec.steps[1].params["v_min"] = 255
    spec.steps[1].params["h_min"] = 100
    try:
        for index, count in enumerate((1, 2, 0)):
            image = np.full((48, 64, 3), 255, np.uint8)
            for rectangle in range(count):
                x = 6 + rectangle * 28
                image[10:32, x:x + 16] = 0
            ref = SourceFrameRef("capture-asset", "capture-revision", source_frame_ordinal=index)
            value = CVFrozenInput.freeze(image, f"frame {index}", provenance=ref.to_dict())
            reference = execute_case(case, value)
            packet = DecodedFramePacket(index, ref, None, value.image(), "BGR")
            observation = processor.process(packet)

            assert reference.state == "completed", reference.error
            assert observation.source_frame_ref == ref
            assert observation.payload["status"] == reference.frame.status.value
            assert observation.payload["has_mask"] == (reference.frame.mask is not None)
            assert observation.payload["contour_count"] == len(reference.frame.contours or ())
            assert observation.payload["metrics"]["compiled_plan_digest"] == reference.compiled_digest == plan_identity
            assert observation.payload["metrics"]["pipeline_source_identity"] == ref.to_dict()
            if detector == "hsv_mask":
                assert observation.payload["contour_count"] == count
    finally:
        processor.close("test_complete")


def test_frame_pipeline_recipe_persists_the_executed_parameters(tmp_path):
    from screen_selector.capture.application.temporal_reader import (
        CapturedFrameTemporalReader, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
    )
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.temporal import TemporalRunSpec, TemporalRunStatus
    from screen_selector.cv.temporal.execution_recipe import validate_temporal_execution_recipe
    from screen_selector.cv.temporal.service import TemporalRunService

    packet = _packet()
    snapshot = TemporalInputSnapshot("frames", (TemporalInputEntry(0, packet.source_frame_ref),))
    reader = CapturedFrameTemporalReader(lambda ordinal, color: packet.image.copy())
    spec = PipelineSpec(steps=[StepSpec("edges", "canny", params={"threshold1": 37})])
    processor = FramePipelineTemporalProcessor(spec)
    spec.steps[0].params["threshold1"] = 96
    store = TemporalRunStoreService(tmp_path / "runs")
    outcome = TemporalRunService(store).execute(
        run_spec=TemporalRunSpec("frozen-frame-pipeline", processor.processor_id, snapshot),
        reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id),
        processor=processor,
    )
    assert outcome.status is TemporalRunStatus.COMPLETED
    query = store.query_service()
    config = query.get_run_config(outcome.run_id)
    recipe = validate_temporal_execution_recipe(config["execution_recipe"])
    delivered = recipe["implementation_provenance"]["frame_pipeline"]
    assert delivered == query.get_run_provenance(outcome.run_id)["frame_pipeline"]
    assert delivered["compiled_plan"]["operations"][0]["canonical_params"]["threshold1"] == 37
    saved = query.query_frame(outcome.run_id, packet.source_frame_ref)[0]
    assert delivered["compiled_plan_digest"] == saved.payload["metrics"]["compiled_plan_digest"]
