import copy
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.core import registry as method_registry
from screen_selector.cv.methods.core.types import CVFrame, CVResult, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.control_contracts import evaluate_predicate
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec, GraphOutputBinding, new_graph_edge, serialize_graph_spec, deserialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.snippets import build_method_flow_snippet_package
from screen_selector.cv.programmable.values import CVValuePayload
from screen_selector.cv.programmable.contracts import default_params, publish_source


@pytest.mark.parametrize("kind,params,payload,expected", [
    ("mask", {"threshold": 25}, np.array([[255, 0], [0, 0]], np.uint8), (True, 25.0)),
    ("mask", {"threshold": 1}, np.zeros((2, 2), np.uint8), (False, 0.0)),
    ("contours", {}, [], (False, 0)),
    ("contours", {}, [np.zeros((3, 1, 2), np.int32)], (True, 1)),
    ("detections", {}, [{"bbox": [0, 0, 2, 2]}], (True, 1)),
    ("elements", {}, {"elements": []}, (False, 0)),
    ("text", {}, "  ", (False, "  ")),
    ("text", {"operator": "contains", "text": "OK"}, "status: ok", (True, "status: ok")),
    ("text", {"operator": "equals", "text": "OK", "ignore_case": False}, "ok", (False, "ok")),
])
def test_cv_predicates_use_explicit_observed_values(kind, params, payload, expected):
    assert evaluate_predicate("condition_" + kind, params, {kind: payload}) == expected


@pytest.mark.parametrize("value,expected,decision", [(None, None, True), (False, False, True),
                                                     (0, False, False), (0, 0.0, True), ("0", 0, False)])
def test_value_presence_and_types_are_not_truthiness(value, expected, decision):
    assert evaluate_predicate("condition_value", {"operator": "eq", "expected": expected},
                              {"values": CVValuePayload(value)}) == (decision, value)


def test_values_path_selects_nested_scalar_and_escaped_keys():
    payload = CVValuePayload({"a/b": [{"~score": 0.9}]})
    assert evaluate_predicate("condition_value", {"path": "/a~1b/0/~0score", "expected": 0.8},
                              {"values": payload}) == (True, 0.9)


@pytest.mark.parametrize("params,payload", [
    ({"path": "/missing"}, {"score": 1}),
    ({"path": "score"}, {"score": 1}),
    ({"path": "/~x"}, {}),
    ({}, []),
    ({}, None),  # Explicit null exists, but cannot be ordered numerically.
    ({"operator": "evil()"}, 1),
    ({"expected": float("nan")}, 1),
])
def test_invalid_data_conditions_are_errors(params, payload):
    with pytest.raises(ValueError):
        evaluate_predicate("condition_value", params, {"values": CVValuePayload(payload)})


@pytest.mark.parametrize("payload", [{"objects": 2, "classes": 1}, {"objects": -1}, {"objects": True}, {"count": 3}, None])
def test_invalid_detection_summary_is_not_a_count(payload):
    with pytest.raises(ValueError):
        evaluate_predicate("condition_detections", {}, {"detections": payload})


def _branch_graph(kind="image", condition="condition_mask"):
    producer_params = {}
    producer_type = "preprocess_grayscale" if kind == "image" else "python_code"
    if producer_type == "python_code":
        producer_params = {"contract": {"version": 1,
            "inputs": [{"key": "image", "kind": "image"}],
            "outputs": [{"key": kind, "kind": kind}]}}
    return GraphSpec(
        nodes=[build_graph_node(node_type, node_id=node_id, params=params) for node_id, node_type, params in (
            ("source", "source_image", {}), ("probe", "canny", {}),
            ("condition", condition, {}), ("yes", producer_type, producer_params),
            ("no", producer_type, producer_params), ("choice", "if_" + kind, {}),
            ("result", "result_output", {}))],
        edges=[new_graph_edge(*edge) for edge in (
            ("source", "image", "probe", "image"),
            ("probe", "mask", "condition", "mask"),
            ("condition", "condition", "choice", "condition"),
            ("source", "image", "yes", "image"), ("source", "image", "no", "image"),
            ("yes", kind, "choice", "true_" + kind), ("no", kind, "choice", "false_" + kind),
            ("choice", kind, "result", kind))],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )


def _run(graph):
    return run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((16, 16, 3), np.uint8)), graph,
                                           python_executable=sys.executable)


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("with_point", [False, True])
@pytest.mark.parametrize("preview", [False, True])
def test_point_is_demanded_only_by_selected_branch_or_explicit_preview(manual, with_point, preview):
    nodes = [build_graph_node(kind, node_id=name) for name, kind in (
        ("source", "source_image"), ("point", "source_point_prompt"), ("auto", "canny"),
        ("choice", "if_mask"), ("result", "result_output"),
    )]
    # On a uniform image the connected component covers the entire frame.
    # Permit that selection so it is distinct from the empty Canny mask.
    nodes.append(build_graph_node("point_region_grow", node_id="manual", params={"max_area_ratio": 1.0}))
    nodes.append(build_graph_node("const_bool", node_id="condition", params={"value": manual}))
    edges = [new_graph_edge(*ports) for ports in (
        ("source", "image", "auto", "image"), ("source", "image", "manual", "image"),
        ("point", "point", "manual", "point"), ("condition", "value", "choice", "condition"),
        ("auto", "mask", "choice", "false_mask"), ("manual", "mask", "choice", "true_mask"),
        ("choice", "mask", "result", "mask"),
    )]
    if preview:
        nodes.append(build_graph_node("preview_output", node_id="preview"))
        edges.append(new_graph_edge("manual", "mask", "preview", "mask"))
    spec = GraphSpec(nodes=nodes, edges=edges, output_binding=GraphOutputBinding(
        result_node_id="result", preview_node_id="preview" if preview else ""))
    source = CVFrame.from_roi_image(np.full((16, 16, 3), 15, np.uint8))
    if with_point:
        source.set_point_prompt(8, 8)
    frame, trace = run_method_flow_on_frame_traced(source, deserialize_graph_spec(serialize_graph_spec(spec)))
    assert [step["id"] for step in trace].count("manual") == int(manual or preview)
    assert [step["id"] for step in trace].count("point") == int(manual or preview)
    outcome = frame.metrics["compiled_result_outcome"]
    assert outcome["state"] == ("error" if manual and not with_point else "present" if manual else "empty"), frame.issue_data()
    assert outcome["preview_state"] == ("absent" if not preview else "present" if with_point else "error")
    assert (frame.normalized_status() == CVResultStatus.OK) == (not manual or with_point)
    if not with_point and (manual or preview):
        for item in outcome["payloads"]:
            if item["state"] == "error":
                assert item["issues"][0]["code"] == "method_flow_point_prompt_required"
                assert item["issues"][0]["details"]["node_id"] == "point"
    if not manual:
        assert frame.mask is not None and not np.any(frame.mask)
        assert not frame.issue_data()
    elif with_point:
        np.testing.assert_array_equal(frame.mask, np.full((16, 16), 255, np.uint8))
    if preview and with_point:
        np.testing.assert_array_equal(frame.artifacts["compiled_result_values"]["preview:mask"],
                                      np.full((16, 16), 255, np.uint8))


def test_conditional_source_image_is_an_explicit_result():
    graph = _branch_graph()
    graph.nodes[2] = build_graph_node("const_bool", node_id="condition", params={"value": False})
    graph.edges = [edge for edge in graph.edges if edge.target_node_id != "condition"
                   and edge.target_port_key not in {"condition", "false_image"}]
    graph.edges.extend([new_graph_edge("condition", "value", "choice", "condition"),
                        new_graph_edge("source", "image", "choice", "false_image")])
    frame, trace = _run(graph)
    assert frame.normalized_status() == CVResultStatus.OK
    assert frame.metrics["method_flow_returned_source"] is True
    assert frame.metrics["compiled_result_outcome"]["state"] == "present"
    assert all(step["id"] not in {"probe", "yes", "no"} for step in trace)


@pytest.mark.parametrize("decision", [False, True])
@pytest.mark.parametrize("kind,payload", [("text", ""), ("contours", []), ("detections", []),
                                        ("elements", []), ("values", CVValuePayload(None))])
def test_typed_choice_keeps_empty_payload_and_only_executes_selected_branch(monkeypatch, decision, kind, payload):
    graph = _branch_graph(kind)
    graph.nodes[2].params["threshold"] = 0 if decision else 100
    calls = []

    def produce(*_args, **_kwargs):
        calls.append(True)
        return CVResult(**{kind: payload})

    # Isolate dispatch/typed graph flow from external Python/runtime provisioning.
    monkeypatch.setattr(method_registry.get_method_by_step_type("python_code"), "run_node_result", produce)
    result, trace = _run(graph)
    assert calls == [True]
    assert not result.metrics.get("error")
    actual = getattr(result, kind)
    assert actual.value is None if kind == "values" else actual == payload
    states = {entry["id"]: entry["runtime_state"] for entry in trace}
    assert states["yes" if decision else "no"] == "executed"
    assert ("no" if decision else "yes") not in states
    rejected = next(edge for edge in result.artifacts["method_flow_edge_payloads"]
                    if edge["target_node_id"] == "choice" and edge["target_port_key"] == ("false_" if decision else "true_") + kind)
    assert rejected["state"] == "rejected"


def test_failed_condition_does_not_run_either_branch_and_keeps_error_edge(monkeypatch):
    graph = _branch_graph()
    calls = []
    monkeypatch.setattr(method_registry.get_method_by_step_type("canny"), "run_node_result",
                        lambda *_args, **_kwargs: CVResult(status=CVResultStatus.RUNTIME_ERROR))
    monkeypatch.setattr(method_registry.get_method_by_step_type("preprocess_grayscale"), "run_node_result",
                        lambda *_args, **_kwargs: calls.append(True))
    result, trace = _run(graph)
    assert calls == []
    assert result.metrics.get("error")
    assert next(entry for entry in trace if entry["id"] == "choice")["runtime_state"] == "error"
    edge = next(edge for edge in result.artifacts["method_flow_edge_payloads"]
                if edge["source_node_id"] == "condition" and edge["target_node_id"] == "choice")
    assert edge["state"] == "error"
    assert not edge["active"]


@pytest.mark.parametrize("params", [{"threshold": True}, {"threshold": -1},
                                    {"threshold": 10**400}, {"threshold": float("nan")},
                                    {"operator": "unknown"}, {"extra": 1}])
def test_invalid_imported_params_block_compile_without_mutating_draft(params):
    graph = _branch_graph()
    graph.nodes[2].params.update(params)
    before = copy.deepcopy(graph.nodes[2].params)
    plan = compile_graph_spec(graph)
    assert not plan.compatible
    assert not next(node for node in plan.nodes if node.id == "condition").runtime_supported
    assert graph.nodes[2].params.keys() == before.keys()
    assert repr(graph.nodes[2].params) == repr(before)


def test_boolean_not_has_one_required_input_and_does_not_run_unused_b(monkeypatch):
    graph = _branch_graph()
    graph.nodes[2] = build_graph_node("logic_boolean", node_id="condition", params={"operator": "not"})
    graph.nodes.append(build_graph_node("const_bool", node_id="constant", params={"value": True}))
    graph.edges = [edge for edge in graph.edges if edge.target_node_id != "condition"]
    graph.edges.append(new_graph_edge("constant", "value", "condition", "a"))
    assert compile_graph_spec(graph).compatible
    graph.nodes.append(build_graph_node("condition_mask", node_id="unused"))
    graph.edges.extend([new_graph_edge("probe", "mask", "unused", "mask"),
                        new_graph_edge("unused", "condition", "condition", "b")])
    def unexpected_run(*_args, **_kwargs):
        pytest.fail("NOT evaluated its unused B dependency")
    monkeypatch.setattr(method_registry.get_method_by_step_type("canny"), "run_node_result", unexpected_run)
    _, trace = _run(graph)
    assert next(entry for entry in trace if entry["id"] == "choice")["debug"]["selected_branch"] == "false"
    graph.edges = [edge for edge in graph.edges if edge.target_node_id != "unused"]
    plan = compile_graph_spec(graph)
    assert plan.compatible
    assert not any(edge.target_node_id == "condition" and edge.target_port_key == "b" for edge in plan.edges)
    assert any(edge.target_port_key == "b" for edge in graph.edges)
    graph.nodes[2].params["operator"] = "and"
    assert not compile_graph_spec(graph).compatible
    graph.edges = [edge for edge in graph.edges if not (edge.target_node_id == "condition" and edge.target_port_key == "b")]
    assert not compile_graph_spec(graph).compatible


def test_mask_choice_snippet_executes_and_exposes_measured_coverage():
    package = build_method_flow_snippet_package("mask_coverage_choice")
    result_node = next(node for node in package.nodes if node.node_type == "result_output")
    graph = GraphSpec(nodes=package.nodes, edges=package.edges,
                      output_binding=GraphOutputBinding(result_node_id=result_node.id))
    assert compile_graph_spec(graph).compatible
    result, trace = _run(graph)
    assert not result.metrics.get("error")
    assert result.mask is not None
    assert result.values.value == 0.0
    choice = next(entry for entry in trace if entry["type"] == "if_mask")
    assert choice["debug"]["selected_branch"] == "false"


def test_missing_selected_branch_is_failure_even_with_available_values():
    graph = _branch_graph()
    graph.edges = [edge for edge in graph.edges if edge.target_port_key != "false_image"]
    graph.edges.append(new_graph_edge("condition", "values", "result", "values"))
    result, _ = _run(graph)
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert any(issue["code"] == "method_flow_selected_branch_unavailable" for issue in result.issue_data())


def test_condition_roundtrip_preserves_parameters_and_execution_digest():
    graph = _branch_graph()
    graph.nodes[2].params = {"operator": "gt", "threshold": 12.75}
    restored = deserialize_graph_spec(serialize_graph_spec(graph))
    condition = next(node for node in restored.nodes if node.id == "condition")
    assert condition.params == graph.nodes[2].params
    assert compile_graph_spec(restored).plan_digest == compile_graph_spec(graph).plan_digest
    condition.params["threshold"] = 13.0
    assert compile_graph_spec(restored).plan_digest != compile_graph_spec(graph).plan_digest


def test_scalar_measurement_can_accompany_image_in_another_spatial_state():
    graph = _branch_graph()
    graph.nodes.append(build_graph_node("preprocess_resize", node_id="resize", params={"mode": "scale", "scale": 0.5}))
    graph.edges = [edge for edge in graph.edges if edge.target_node_id != "result"]
    graph.edges.extend([new_graph_edge("source", "image", "resize", "image"),
                        new_graph_edge("resize", "image", "result", "image"),
                        new_graph_edge("condition", "values", "result", "values")])
    result, _ = _run(graph)
    assert not result.issue_data()
    assert result.values.value == 0.0
    assert result.image.shape[:2] == (8, 8)


def test_real_python_value_controls_cv_branch_without_boolean_cast():
    params = default_params("python_code")
    params.update({"trusted_code": True, "contract": {"version": 1,
        "inputs": [{"key": "image", "kind": "image"}],
        "outputs": [{"key": "values", "kind": "values"}]}})
    params = publish_source(params, 'def process(inputs):\n    return {"values": {"score": float(inputs["image"].mean()) / 255}}\n')
    graph = _branch_graph()
    graph.nodes[1] = build_graph_node("python_code", node_id="probe", params=params)
    graph.nodes[2] = build_graph_node("condition_value", node_id="condition",
                                    params={"path": "/score", "operator": "le", "expected": 0.25})
    graph.edges = [edge for edge in graph.edges if edge.target_node_id != "condition"]
    graph.edges.extend([new_graph_edge("probe", "values", "condition", "values"),
                        new_graph_edge("probe", "values", "result", "values")])
    result, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((16, 16, 3), np.uint8)), graph,
        panel=SimpleNamespace(_allow_python_code_preview=True), python_executable=sys.executable,
    )
    assert result.normalized_status() == CVResultStatus.OK
    assert result.values.value == {"score": 0.0}
    assert next(entry for entry in trace if entry["id"] == "choice")["debug"]["selected_branch"] == "true"
    assert "no" not in {entry["id"] for entry in trace}
