from __future__ import annotations

import pytest

from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    build_graph_node,
    get_graph_node_authoring_catalog,
)
from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
    MethodFlowClipboardPackage,
    paste_clipboard_package,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.models import GraphEdgeSpec, GraphSpec
from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.temporal.graph import (
    TemporalGraphProcessor,
    TemporalPortKind,
    temporal_graph_from_method_flow,
    validate_temporal_graph,
)
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
)


def test_temporal_authoring_catalog_exposes_only_executable_bounded_subset():
    frame_catalog = get_graph_node_authoring_catalog(
        execution_family="frame"
    )
    temporal_catalog = get_graph_node_authoring_catalog(
        execution_family="temporal"
    )

    assert "canny" in frame_catalog
    assert "source_frame_stream" not in frame_catalog
    assert set(temporal_catalog) == {
        "source_frame_stream",
        "temporal_motion_detector",
        "temporal_stabilizer",
        "temporal_tracker",
    }
    assert "canny" not in temporal_catalog
    assert "temporal_window" not in temporal_catalog
    assert "temporal_event_builder" not in temporal_catalog


def test_legacy_unsupported_temporal_node_fails_during_graph_compile():
    source = build_graph_node("source_frame_stream", node_id="source")
    window = build_graph_node("temporal_window", node_id="window")
    graph = GraphSpec(
        nodes=[source, window],
        edges=[
            GraphEdgeSpec(
                "e1",
                "source",
                "frames",
                "window",
                "frames",
            )
        ],
        execution_family="temporal",
    )

    plan = compile_graph_spec(graph)

    assert plan.compatible is False
    assert any(
        "Temporal graph compile failed" in issue
        and "temporal_window" in issue
        for issue in plan.issues
    )


def test_temporal_graph_rejects_multiple_frame_stream_sources_in_common_compile():
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_frame_stream", node_id="source-a"),
            build_graph_node("source_frame_stream", node_id="source-b"),
        ],
        execution_family="temporal",
    )

    plan = compile_graph_spec(graph)

    assert plan.compatible is False
    assert plan.issues == (
        'Graph contains 2 enabled "source_frame_stream" nodes; '
        "only one is allowed.",
    )


def test_temporal_clipboard_reuses_existing_frame_stream_source():
    graph = GraphSpec(
        nodes=[build_graph_node("source_frame_stream", node_id="source")],
        execution_family="temporal",
    )
    package = MethodFlowClipboardPackage(
        nodes=[
            build_graph_node(
                "source_frame_stream",
                node_id="copied-source",
            )
        ],
    )

    result = paste_clipboard_package(graph, package)

    assert result.ok is True
    assert result.nodes == []
    assert [node.node_type for node in graph.nodes] == ["source_frame_stream"]


def test_temporal_stabilizer_catalog_compiles_with_explicit_provider():
    source = build_graph_node("source_frame_stream", node_id="source")
    stabilizer = build_graph_node("temporal_stabilizer", node_id="stabilizer")
    assert "provider_id" not in stabilizer.params
    stabilizer.params["provider_id"] = (
        UavSparseStabilizationProcessor.processor_id
    )
    graph = GraphSpec(
        nodes=[source, stabilizer],
        edges=[GraphEdgeSpec("e1", "source", "frames", "stabilizer", "frames")],
        metadata={"graph_id": "uav-stabilization"},
        execution_family="temporal",
    )

    plan = compile_graph_spec(graph)
    assert plan.compatible and all(node.runtime_supported for node in plan.nodes)
    assert not any("not wired" in warning for warning in plan.warnings)
    compiled = temporal_graph_from_method_flow(graph)

    assert compiled.nodes[1].provider_id == UavSparseStabilizationProcessor.processor_id
    assert compiled.nodes[1].input_kind is TemporalPortKind.FRAME_STREAM
    assert compiled.nodes[1].output_kind is TemporalPortKind.OBSERVATION_SERIES
    assert validate_temporal_graph(
        compiled, build_temporal_provider_registry(AppMode.UAV), scope="live"
    ) == ()
    processor = TemporalGraphProcessor(
        compiled, build_temporal_provider_registry(AppMode.UAV), scope="live"
    )
    applied = processor.execution_provenance["graph_nodes"][0]
    assert applied["provider_id"] == UavSparseStabilizationProcessor.processor_id
    assert applied["params"]["window_size"] == 21
    assert applied["params"]["ema_alpha"] == 0.2


def test_stabilizer_to_detector_is_rejected_without_transformed_frame_stream():
    source = build_graph_node("source_frame_stream", node_id="source")
    stabilizer = build_graph_node("temporal_stabilizer", node_id="stabilizer")
    stabilizer.params["provider_id"] = (
        UavSparseStabilizationProcessor.processor_id
    )
    detector = build_graph_node("temporal_motion_detector", node_id="detector")
    graph = GraphSpec(
        nodes=[source, stabilizer, detector],
        edges=[
            GraphEdgeSpec("e1", "source", "frames", "stabilizer", "frames"),
            GraphEdgeSpec("e2", "stabilizer", "stabilization", "detector", "frames"),
        ],
        metadata={"graph_id": "invalid-materialized-chain"},
        execution_family="temporal",
    )

    with pytest.raises(ValueError, match="supported frame_stream edge"):
        temporal_graph_from_method_flow(graph)


def test_generic_stabilizer_requires_explicit_provider_selection():
    source = build_graph_node("source_frame_stream", node_id="source")
    stabilizer = build_graph_node(
        "temporal_stabilizer",
        node_id="stabilizer",
    )
    graph = GraphSpec(
        nodes=[source, stabilizer],
        edges=[
            GraphEdgeSpec(
                "e1",
                "source",
                "frames",
                "stabilizer",
                "frames",
            )
        ],
        execution_family="temporal",
    )

    with pytest.raises(ValueError, match="explicit provider_id"):
        temporal_graph_from_method_flow(graph)


def test_registry_exposes_only_bounded_stabilizer_parameters_and_provenance():
    registry = build_temporal_provider_registry(AppMode.UAV)
    descriptor = next(
        item for item in registry.descriptors()
        if item.provider_id == UavSparseStabilizationProcessor.processor_id
    )
    assert descriptor.method_id == "stabilize_camera_motion"
    assert descriptor.algorithm_id == "opencv.gftt_pyr_lk_affine_partial_ransac"
    assert descriptor.output_kinds == (
        "uav_stabilization_transform",
    )
    assert descriptor.supports_live is True
    assert descriptor.presentation_support == "trajectory"
    assert tuple(
        schema.output_kind for schema in descriptor.output_schemas
    ) == ("uav_stabilization_transform",)
    assert {item.name for item in descriptor.params} == {
        "max_corners", "quality_level", "min_distance", "block_size",
        "window_size", "pyramid_levels", "criteria_iterations",
        "criteria_epsilon", "max_lk_error", "max_fb_error", "min_tracks",
        "min_inliers", "min_inlier_ratio", "ransac_reproj_threshold",
        "max_rotation_deg", "min_scale", "max_scale", "min_overlap_ratio",
        "ema_alpha", "valid_rect_window", "emit_track_points", "max_debug_tracks",
    }
    processor = registry.create(descriptor.provider_id)
    assert processor.execution_provenance["dependency_versions"]["opencv"]
    assert processor.execution_provenance["target"] == "cpu"
