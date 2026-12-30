"""Action-layer regression probes without a widget or an external model."""
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from ai_agent import ActionRequest
from ai_agent.adapters.cv import CVAgentAdapter, _build_runtime_trace_summary
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from ai_agent.contracts import ActionStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_authoring_catalog
from screen_selector.cv.pipeline.method_graph_ui.operation_search import NO_MATCH, operation_match_score
from tests.agent_test_doubles import apply_previewed_action
from tests.test_ai_agent_cv_graph_draft_insert_apply import _runtime_with_graph_panel


def _apply(runtime, kind, **payload):
    Draft202012Validator(cv_workflow_input_schemas()[kind]).validate(payload)
    result = apply_previewed_action(runtime, ActionRequest(kind, payload, confirmed=True))
    assert result.status is ActionStatus.APPLIED, (result.error_code, result.message)
    return result.output_payload


def test_temporal_fanout_and_provider_settings_are_preserved_on_patch():
    runtime, panel = _runtime_with_graph_panel()
    _apply(runtime, "cv.create_graph_draft", execution_family="temporal",
           nodes=["source_frame_stream", "temporal_motion_detector",
                  {"node_type": "temporal_motion_detector", "params": {"reference_frames": 1}}])
    graph = panel.pipeline_editor.get_graph_spec()
    source = next(node for node in graph.nodes if node.node_type == "source_frame_stream")
    first = next(node for node in graph.nodes if node is not source and "reference_frames" not in node.params)
    second = next(node for node in graph.nodes if node.params.get("reference_frames") == 1)
    assert {edge.target_node_id for edge in graph.edges} == {first.id, second.id}
    assert all(edge.source_node_id == source.id for edge in graph.edges)
    _apply(runtime, "cv.patch_graph_spec", operations=[
        {"op": "update_node", "node_id": second.id, "params": {"reference_frames": 2}}])
    graph = panel.pipeline_editor.get_graph_spec()
    params = {node.id: node.params for node in graph.nodes}
    assert params[second.id]["reference_frames"] == 2
    assert "reference_frames" not in params[first.id]


def test_repeat_arguments_and_revision_checked_body_changes():
    runtime, panel = _runtime_with_graph_panel()
    graph = panel.pipeline_editor.get_graph_spec()
    _apply(runtime, "cv.patch_graph_spec", operations=[
        {"op": "insert_node", "node_type": "graph_repeat", "edge_id": graph.edges[0].id,
         "as": "repeat", "params": {"max_iterations": 2, "timeout_ms": 600}},
        {"op": "update_node", "node_id": "$repeat", "params": {"arguments": {"gamma": 1.2}}},
    ])
    graph = panel.pipeline_editor.get_graph_spec()
    repeat = next(node for node in graph.nodes if node.node_type == "graph_repeat")
    assert repeat.params["max_iterations"] == 2 and repeat.params["timeout_ms"] == 600
    assert repeat.params["arguments"] == {"gamma": 1.2}
    operation = {"op": "patch_definition", "node_id": repeat.id, "expected_revision": 1,
                 "operations": [{"op": "add_node", "node_type": "canny", "as": "edge"},
                                {"op": "connect", "source_node_id": "source", "source_port_key": "image",
                                 "target_node_id": "$edge", "target_port_key": "image"}],
                 "outputs": [*repeat.params["definition"]["outputs"],
                             {"key": "edge", "kind": "mask", "label": "Edges", "node_id": "$edge", "port": "mask"}]}
    _apply(runtime, "cv.patch_graph_spec", operations=[operation])
    graph = panel.pipeline_editor.get_graph_spec()
    repeat = next(node for node in graph.nodes if node.node_type == "graph_repeat")
    assert repeat.params["definition"]["revision"] == 2
    assert repeat.params["arguments"] == {"gamma": 1.2}
    assert [port.key for port in repeat.outputs] == ["image", "edge"]
    stale = runtime.preview_action(ActionRequest("cv.patch_graph_spec", {"operations": [operation]}))
    assert stale.error_code == "agent.cv.graph_definition_invalid"
    assert panel.pipeline_editor.get_graph_spec() is graph


def test_agent_can_edit_a_composition_inside_another_body():
    runtime, panel = _runtime_with_graph_panel()
    _apply(runtime, "cv.create_graph_draft", nodes=["source_image", "graph_subgraph", "result_output"])
    graph = panel.pipeline_editor.get_graph_spec()
    outer = next(n for n in graph.nodes if n.node_type == "graph_subgraph")
    edge = outer.params["definition"]["graph"]["edges"][0]["id"]
    _apply(runtime, "cv.patch_graph_spec", operations=[{
        "op": "patch_definition", "node_id": outer.id, "expected_revision": 1,
        "operations": [
            {"op": "insert_node", "edge_id": edge, "node_type": "graph_subgraph", "as": "inner"},
            {"op": "patch_definition", "node_id": "$inner", "expected_revision": 1,
             "operations": [{"op": "update_node", "node_id": "gamma", "params": {"gamma": 1.3}}]},
        ],
    }])
    graph = panel.pipeline_editor.get_graph_spec()
    body = next(n for n in graph.nodes if n.id == outer.id).params["definition"]
    inner = next(n for n in body["graph"]["nodes"] if n["node_type"] == "graph_subgraph")
    assert body["revision"] == inner["params"]["definition"]["revision"] == 2
    step = next(n for n in inner["params"]["definition"]["graph"]["nodes"] if n["id"] == "gamma")
    assert step["params"]["gamma"] == 1.3


@pytest.mark.parametrize("outputs", [("detail", "summary"), ("summary", "detail")])
def test_insert_uses_named_ports_even_when_declarations_are_reversed(outputs):
    runtime, panel = _runtime_with_graph_panel()
    _apply(runtime, "cv.create_graph_draft", nodes=["source_image", {
        "node_type": "ai_request", "params": {"contract": {
            "version": 1, "inputs": [{"key": "pixels", "kind": "image"}],
            "outputs": [{"key": "report", "kind": "text"}]}}}, "result_output"])
    graph = panel.pipeline_editor.get_graph_spec()
    edge = next(edge for edge in graph.edges if edge.source_port_key == "report")
    operation = {"op": "insert_node", "node_type": "ai_request", "edge_id": edge.id,
                 "params": {"contract": {"version": 1, "inputs": [{"key": "sample", "kind": "text"}],
                                          "outputs": [{"key": key, "kind": "text"} for key in outputs]}}}
    preview = runtime.preview_action(ActionRequest("cv.patch_graph_spec", {"operations": [operation]}))
    assert preview.error_code == "agent.cv.graph_patch_insert_ports_ambiguous", preview.message
    assert panel.pipeline_editor.get_graph_spec() is graph
    _apply(runtime, "cv.patch_graph_spec", operations=[{**operation, "output_port_key": "summary"}])
    graph = panel.pipeline_editor.get_graph_spec()
    assert any(edge.source_port_key == "summary" for edge in graph.edges)


@pytest.mark.parametrize("selection", ["frame_trial", "variant"])
@pytest.mark.parametrize("runtime_kind", ["advanced_method_flow", "linear_pipeline"])
def test_trace_projection_uses_selected_run_or_reports_missing(selection, runtime_kind):
    from screen_selector.cv.methods.core.types import CVFrame

    frame = CVFrame()
    frame.metrics = {"runtime": runtime_kind}
    rows = [{"id": name, "runtime_state": "executed", "ms": 2} for name in ("one", "two")]
    trials = SimpleNamespace(viewing=selection == "frame_trial",
                             selected_result=SimpleNamespace(frame=frame, pipeline_trace=rows), frame_index=3)
    run = SimpleNamespace(frame=frame, trace=rows, state="completed")
    lab = SimpleNamespace(study=None, selected_run=lambda: run)
    editor = SimpleNamespace(variant_scope=SimpleNamespace(active=selection == "variant", lab=lab))
    panel = SimpleNamespace(frame_trials=trials, pipeline_editor=editor, _pipeline_step_previews=[{"id": "stale"}])
    spec = SimpleNamespace(kind="cv.summarize_runtime_trace", competence="cv")
    summary, _, error = _build_runtime_trace_summary(panel, spec, adapter_key="cv")
    assert error is None
    short = CVAgentAdapter(panel).tool_output(spec.kind, {"runtime_trace_summary": summary})["runtime_trace_summary"]
    assert summary["trace_len"] == short["trace_len"] == 2
    assert [row["id"] for row in short["last_steps"]] == ["one", "two"]
    assert short["status_counts"] == {"executed": 2} and short["total_ms"] == 4
    assert short["selection"] == selection
    assert short["frame_index"] == (3 if selection == "frame_trial" else None)
    label = "nodes" if runtime_kind == "advanced_method_flow" else "steps"
    assert f"traced {label}: 2" in summary["runtime_text"]
    trials.selected_result = run = None
    assert _build_runtime_trace_summary(panel, spec, adapter_key="cv")[2].error_code == "agent.cv.runtime_trace_missing"


def test_search_distinguishes_lists_from_several_input_ports():
    catalog = get_graph_node_authoring_catalog()

    def matches(query):
        return {key for key, desc in catalog.items() if operation_match_score(query, key, desc)[0] < NO_MATCH}

    assert "merge_mask" in matches("in:mask+")
    assert "merge_image" not in matches("in:image in:image")
    assert "image_blend" in matches("in:image in:image")
    assert "graph_repeat" in matches("повторить")
    assert "roi_map" in matches("по каждому объекту")
    assert "if_image" in matches("ветвление")
    assert "before_after_diff" in matches("сравнить снимки")


def test_agent_move_and_insert_preserve_the_requested_input_position():
    runtime, panel = _runtime_with_graph_panel()
    graph = panel.pipeline_editor.get_graph_spec()
    source = next(node for node in graph.nodes if node.node_type == "source_image")
    _apply(runtime, "cv.patch_graph_spec", operations=[
        {"op": "insert_node", "edge_id": graph.edges[0].id, "node_type": "merge_image", "as": "merge"},
        {"op": "add_node", "node_type": "preprocess_gamma", "as": "gamma"},
        {"op": "connect", "source_node_id": source.id, "source_port_key": "image",
         "target_node_id": "$gamma", "target_port_key": "image"},
        {"op": "connect", "source_node_id": "$gamma", "source_port_key": "image",
         "target_node_id": "$merge", "target_port_key": "images", "input_order": 0},
    ])
    graph = panel.pipeline_editor.get_graph_spec()
    original = next(edge for edge in graph.edges if edge.source_node_id == source.id and edge.target_port_key == "images")
    assert original.input_order == 1
    _apply(runtime, "cv.patch_graph_spec", operations=[
        {"op": "move_edge", "edge_id": original.id, "input_order": 0},
        {"op": "insert_node", "edge_id": original.id, "node_type": "preprocess_grayscale"},
    ])
    inspected = runtime.preview_action(ActionRequest("cv.inspect_graph")).preview_payload
    edges = [edge for edge in inspected["edges"] if edge["target_port_key"] == "images"]
    gray = next(node for node in inspected["nodes"] if node["node_type"] == "preprocess_grayscale")
    assert {edge["input_order"] for edge in edges} == {0, 1}
    assert next(edge for edge in edges if edge["input_order"] == 0)["source_node_id"] == gray["id"]


def test_temporal_graph_rejects_mislabelled_provider_but_accepts_mask_tracks():
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphEdgeSpec, GraphSpec
    from screen_selector.cv.temporal.graph import temporal_graph_from_method_flow

    tracker = build_graph_node("temporal_tracker", node_id="tracker",
                               params={"provider_id": "screph.opencv.motion_mog2.v1"})
    graph = GraphSpec(execution_family="temporal",
                      nodes=[build_graph_node("source_frame_stream", node_id="frames"), tracker],
                      edges=[GraphEdgeSpec("wire", "frames", "frames", "tracker", "frames")])
    with pytest.raises(ValueError, match="provider_role_mismatch"):
        temporal_graph_from_method_flow(graph)
    tracker.params["provider_id"] = "meta.sam2_worker.v1"
    assert temporal_graph_from_method_flow(graph).nodes[-1].output_kind.value == "track_series"
