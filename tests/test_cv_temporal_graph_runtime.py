from __future__ import annotations

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket, ImageSequenceTemporalFrameReader, TemporalInputEntry, TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureSourceFrameResolver, RegisteredTemporalSource,
)
from screen_selector.capture.domain.external_sources import SOURCE_KIND_IMAGE_FOLDER, MediaSourceSpec
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.providers import build_default_temporal_provider_registry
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
from screen_selector.cv.temporal import (
    SequentialTemporalRunner, TemporalGraphEdge, TemporalGraphNode,
    TemporalGraphProcessor, TemporalGraphSpec, TemporalPortKind, TemporalRunSpec,
    validate_temporal_graph,
    temporal_graph_from_method_flow,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.models import GraphEdgeSpec, GraphSpec
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.output_schema import TemporalOutputSchema
from screen_selector.cv.temporal.processors.motion import MotionMog2Processor


def _graph():
    return TemporalGraphSpec(
        "motion_flow",
        (
            TemporalGraphNode(
                "source", "frame_stream_input",
                output_kind=TemporalPortKind.FRAME_STREAM,
            ),
            TemporalGraphNode(
                "motion", "temporal_processor", MotionMog2Processor.processor_id,
                {"history": 3, "minimum_area": 1},
                input_kind=TemporalPortKind.FRAME_STREAM,
            ),
        ),
        (TemporalGraphEdge("source", "motion", TemporalPortKind.FRAME_STREAM),),
    )


def test_temporal_graph_validates_ports_live_future_and_export_status():
    registry = build_default_temporal_provider_registry()
    graph = _graph()
    invalid_live = TemporalGraphSpec(
        "future", (
            graph.nodes[0],
            TemporalGraphNode(
                "future", "temporal_processor", MotionMog2Processor.processor_id,
                input_kind=TemporalPortKind.FRAME_STREAM, future_frames=1,
            ),
        ),
        (TemporalGraphEdge("source", "future", TemporalPortKind.FRAME_STREAM),),
    )

    assert validate_temporal_graph(graph, registry, scope="offline_range") == ()
    assert validate_temporal_graph(invalid_live, registry, scope="live")[0].code == "live_future_unsupported"
    assert graph.linear_export_status["exportable"] is False


def test_stateful_temporal_graph_executes_through_sequential_runner(tmp_path):
    paths = []
    for index, value in enumerate((0, 255)):
        path = tmp_path / f"frame_{index}.png"
        assert cv2.imwrite(str(path), np.full((8, 8, 3), value, np.uint8))
        paths.append(str(path))
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path),
        resolved_frame_paths=tuple(paths),
    )
    snapshot = TemporalInputSnapshot(
        "graph_snapshot",
        tuple(
            TemporalInputEntry(
                index, SourceFrameRef(source.asset_id, source.asset_revision_id, source_frame_ordinal=index)
            )
            for index in range(2)
        ),
    )
    reader = ImageSequenceTemporalFrameReader(
        CaptureSourceFrameResolver((RegisteredTemporalSource(source),))
    )
    processor = TemporalGraphProcessor(
        _graph(), build_default_temporal_provider_registry(), scope="offline_range"
    )

    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("graph_run", processor.processor_id, snapshot),
        reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id),
        processor=processor,
    )

    assert outcome.status.value == "completed"
    assert len(outcome.observations) == 4
    assert all(item.payload["temporal_node_id"] == "motion" for item in outcome.observations)
    assert all(item.payload["node_latency_ms"] >= 0 for item in outcome.observations)
    provenance = processor.execution_provenance
    assert provenance["implementation_version"] == "2"
    assert len(provenance["compiled_graph_digest"]) == 64
    assert [
        item["node_id"]
        for item in provenance["compiled_graph"]["nodes"]
    ] == ["source", "motion"]
    assert provenance["compiled_graph"]["edges"] == [
        {
            "edge_id": "",
            "source_node_id": "source",
            "target_node_id": "motion",
            "kind": "frame_stream",
        }
    ]
    assert provenance["output_kinds"] == [
        "motion_metric",
        "motion_regions",
    ]
    assert [
        item["output_kind"]
        for item in provenance["output_schemas"]
    ] == ["motion_metric", "motion_regions"]

    projections = tuple(
        SimpleNamespace(
            timeline_frame_index=index,
            sequence_number=index,
            observations=tuple(
                observation
                for observation in outcome.observations
                if observation.sequence_number == index
            ),
            issue_codes=(),
        )
        for index in range(2)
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
        default_sequence_input_policy(
            SequenceInputPattern.STATEFUL_STREAM
        ),
    )
    assert active is not None
    presentation = build_sequence_output_presentation(
        TemporalOutputSchema.from_mapping(
            provenance["output_schemas"][0]
        ),
        input_ref=active.input_ref,
        viewport_projections=projections,
        active_projections=(projections[1],),
        fallback_anchor=1,
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.view_kind is SequenceOutputViewKind.PLOT
    assert presentation.series


def test_method_editor_temporal_subset_compiles_without_dropping_nodes_or_edges():
    source = build_graph_node("source_frame_stream", node_id="source")
    motion = build_graph_node("temporal_motion_detector", node_id="motion")
    graph = GraphSpec(
        nodes=[source, motion],
        edges=[GraphEdgeSpec("edge", "source", "frames", "motion", "frames")],
        metadata={"graph_id": "ui_motion"},
        execution_family="temporal",
    )

    compiled = temporal_graph_from_method_flow(graph)

    assert compiled.graph_id == "ui_motion"
    assert [node.node_id for node in compiled.nodes] == ["source", "motion"]
    assert compiled.nodes[1].provider_id == MotionMog2Processor.processor_id
    assert compiled.edges == (
        TemporalGraphEdge(
            "source",
            "motion",
            TemporalPortKind.FRAME_STREAM,
            edge_id="edge",
        ),
    )
    assert validate_temporal_graph(
        compiled, build_default_temporal_provider_registry(), scope="offline_range"
    ) == ()
    processor = TemporalGraphProcessor(
        compiled,
        build_default_temporal_provider_registry(),
        scope="offline_range",
    )
    provenance = processor.execution_provenance
    assert provenance["compiled_graph"]["nodes"][1][
        "authoring_node_type"
    ] == "temporal_motion_detector"
    assert provenance["compiled_graph"]["edges"][0]["edge_id"] == "edge"
    assert len(provenance["compiled_graph_digest"]) == 64


def test_temporal_editor_and_runtime_fan_out_one_stream_to_independent_detectors():
    source = build_graph_node("source_frame_stream", node_id="source")
    first = build_graph_node("temporal_motion_detector", node_id="first")
    second = build_graph_node("temporal_motion_detector", node_id="second")
    second.params["reference_frames"] = 1
    graph = GraphSpec(
        nodes=[source, first, second],
        edges=[
            GraphEdgeSpec("one", "source", "frames", "first", "frames"),
            GraphEdgeSpec("two", "source", "frames", "second", "frames"),
        ],
        execution_family="temporal",
    )

    plan = compile_graph_spec(graph)
    assert plan.compatible, plan.issues
    assert not plan.linear_pipeline_exportable
    assert set(plan.ordered_method_node_ids) == {"first", "second"}

    processor = TemporalGraphProcessor(
        temporal_graph_from_method_flow(graph), build_default_temporal_provider_registry()
    )
    packet = DecodedFramePacket(
        0, SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        None, np.zeros((8, 8, 3), dtype=np.uint8), "BGR",
    )
    processor.open(TemporalExecutionContext("fan-out"))
    try:
        observations = processor.process(packet)
    finally:
        processor.close("completed")

    assert {
        item.payload["temporal_node_id"]: item.payload["warmup"]
        for item in observations if item.output_kind == "motion_metric"
    } == {"first": False, "second": True}


@pytest.mark.parametrize("output, input_", [("unknown", "frames"), ("frames", "unknown")])
def test_temporal_lowering_preserves_the_editor_port_contract(output, input_):
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_frame_stream", node_id="source"),
            build_graph_node("temporal_motion_detector", node_id="motion"),
        ],
        edges=[GraphEdgeSpec("broken", "source", output, "motion", input_)],
        execution_family="temporal",
    )
    assert not compile_graph_spec(graph).compatible
    with pytest.raises(ValueError, match="broken"):
        temporal_graph_from_method_flow(graph)


def test_method_editor_temporal_lowering_respects_enabled_nodes_and_edges():
    source = build_graph_node("source_frame_stream", node_id="source")
    disabled_motion = build_graph_node(
        "temporal_motion_detector",
        node_id="disabled-motion",
    )
    disabled_motion.enabled = False
    active_motion = build_graph_node(
        "temporal_motion_detector",
        node_id="active-motion",
    )
    inactive_frame_source = build_graph_node(
        "source_image",
        node_id="frame-source",
    )
    inactive_frame_sink = build_graph_node(
        "result_output",
        node_id="frame-result",
    )
    graph = GraphSpec(
        nodes=[
            source,
            disabled_motion,
            active_motion,
            inactive_frame_source,
            inactive_frame_sink,
        ],
        edges=[
            GraphEdgeSpec(
                "disabled-node-edge",
                "source",
                "frames",
                "disabled-motion",
                "frames",
            ),
            GraphEdgeSpec(
                "disabled-edge",
                "source",
                "frames",
                "active-motion",
                "frames",
                enabled=False,
            ),
            GraphEdgeSpec(
                "inactive-frame-edge",
                "frame-source",
                "image",
                "frame-result",
                "image",
            ),
        ],
        execution_family="temporal",
    )

    compiled = temporal_graph_from_method_flow(graph)

    assert [node.node_id for node in compiled.nodes] == [
        "source",
        "active-motion",
    ]
    assert compiled.edges == ()
