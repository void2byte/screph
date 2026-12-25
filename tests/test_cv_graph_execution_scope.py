import numpy as np
import pytest

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import analyze_method_flow_runtime, run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec, analyze_presentation_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.validation_navigator import build_validation_findings


def graph_with_unused_branch():
    return GraphSpec(
        nodes=[build_graph_node(kind, node_id=key) for key, kind in (
            ("source", "source_image"), ("gray", "preprocess_grayscale"),
            ("result", "result_output"), ("unused", "preprocess_gamma"),
            ("preview", "preview_output"),
        )],
        edges=[new_graph_edge("source", "image", "gray", "image"),
               new_graph_edge("gray", "image", "result", "image"),
               new_graph_edge("unused", "image", "preview", "image")],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )


@pytest.mark.parametrize("broken", ["disconnected", "unknown", "cycle", "unused_bad_edge"])
def test_unused_errors_are_visible_but_do_not_block_selected_result(broken):
    graph = graph_with_unused_branch()
    if broken == "unknown":
        graph.nodes[3].node_type = "not_registered"
    elif broken == "cycle":
        graph.edges.append(new_graph_edge("unused", "image", "unused", "image"))
    elif broken == "unused_bad_edge":
        graph.edges.append(new_graph_edge("gray", "missing_port", "unused", "image"))
    report = analyze_graph_spec(graph)
    assert report.compatible
    assert not [finding for finding in build_validation_findings(report) if finding.severity == "blocker"]
    assert [finding for finding in build_validation_findings(report) if finding.severity == "warning"]
    plan = compile_graph_spec(graph)
    assert plan.compatible
    assert analyze_method_flow_runtime(graph).executable
    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, np.uint8)), graph, compiled_plan=plan
    )
    assert not frame.metrics.get("error")
    assert frame.image is not None
    assert all(entry["runtime_state"] == "skipped" for entry in trace if entry["id"] == "unused")


def test_selecting_broken_preview_makes_its_errors_blocking():
    graph = graph_with_unused_branch()
    graph.output_binding = GraphOutputBinding(result_node_id="result", preview_node_id="preview")
    assert not analyze_graph_spec(graph).compatible
    assert not compile_graph_spec(graph).compatible
    assert not analyze_method_flow_runtime(graph).executable


def test_unused_point_source_does_not_require_a_click():
    graph = graph_with_unused_branch()
    graph.nodes.extend([build_graph_node("source_point_prompt", node_id="point"),
                        build_graph_node("flood_fill", node_id="fill")])
    graph.edges.append(new_graph_edge("point", "point_prompt", "fill", "point_prompt"))
    frame = CVFrame.from_roi_image(np.zeros((8, 8, 3), np.uint8))
    support = analyze_method_flow_runtime(graph, frame=frame)
    assert support.executable
    assert not support.requires_point_prompt


def test_presentation_policy_checks_only_the_selected_output_paths():
    graph = graph_with_unused_branch()
    graph.nodes[3] = build_graph_node("template_match", node_id="unused")
    assert analyze_presentation_graph_spec(graph).allowed

    graph.output_binding = GraphOutputBinding(result_node_id="result", preview_node_id="preview")
    assert analyze_presentation_graph_spec(graph).code == "method_not_allowed_for_presentation"
