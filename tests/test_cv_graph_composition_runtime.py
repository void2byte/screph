from copy import deepcopy
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from runtime.qt_jobs import JobCancelled
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import default_definition, publish_definition
from screen_selector.cv.pipeline.method_graph_ui.composition_runtime import (
    CompositionFailure, GraphBudget, GraphBudgetExceeded, GraphInvocation, ROI_BATCH_SCHEMA, execute_composition,
)
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphOutputBinding, GraphSpec, new_graph_edge
from screen_selector.cv.programmable.contracts import OperationContract, OperationPort, default_params, publish_source


def _frame(source="frozen-frame"):
    image = np.arange(16 * 20 * 3, dtype=np.uint16).reshape(16, 20, 3).astype(np.uint8)
    return CVFrame.from_roi_image(image, source_identity={"source_ref": source, "revision": "sha256:input"})


def _execute(kind, definition=None, *, frame=None, detections=None, **kwargs):
    frame = frame or _frame()
    params = {"definition": definition or default_definition(kind)}
    params.update(kwargs.pop("params", {}))
    inputs = {"image": frame.working_image}
    frames = {"image": frame}
    if kind == "roi_map":
        inputs["detections"] = [] if detections is None else detections
        frames["detections"] = frame
    return execute_composition(kind, params, inputs, frames, **kwargs)


def _python_definition(source, *, outputs=(("image", "image"), ("values", "values")), item=True):
    params = default_params("python_code")
    ports = (OperationPort("image", "image"), OperationPort("item", "values")) if item else (OperationPort("image", "image"),)
    params["contract"] = OperationContract(ports, tuple(OperationPort(*entry) for entry in outputs)).to_dict()
    params["trusted_code"] = True
    params = publish_source(params, source)
    nodes = [build_graph_node("source_image", node_id="source"),
             build_graph_node("python_code", node_id="python", params=params),
             build_graph_node("result_output", node_id="result")]
    edges = [new_graph_edge("source", "image", "python", "image")]
    inputs = [{"key": "image", "label": "Pixels", "kind": "image", "node_id": "source"}]
    if item:
        nodes.append(build_graph_node("graph_input", node_id="context", params={"name": "item", "kind": "values"}))
        edges.append(new_graph_edge("context", "value", "python", "item"))
        inputs.append({"key": "item", "label": "Context", "kind": "values", "node_id": "context"})
    edges.extend(new_graph_edge("python", key, "result", kind) for key, kind in outputs)
    graph = GraphSpec(nodes=nodes, edges=edges, output_binding=GraphOutputBinding(result_node_id="result"))
    return publish_definition(graph, inputs=inputs, outputs=[{"key": key, "label": key, "kind": kind, "node_id": "python", "port": key} for key, kind in outputs])


def _worker_kwargs():
    return {"panel": SimpleNamespace(_allow_custom_execution=True), "python_executable": sys.executable}


def test_named_masks_share_execution_and_retain_separate_coordinate_frames():
    graph = GraphSpec(nodes=[
        build_graph_node("source_image", node_id="source"),
        build_graph_node("preprocess_grayscale", node_id="common"),
        build_graph_node("canny", node_id="large"),
        build_graph_node("preprocess_resize", node_id="scale", params={"mode": "scale", "scale": 0.5}),
        build_graph_node("canny", node_id="small"),
    ], edges=[new_graph_edge(start, "image", end, "image") for start, end in (
        ("source", "common"), ("common", "large"), ("common", "scale"), ("scale", "small"),
    )])
    definition = publish_definition(graph,
        inputs=[{"key": "image", "kind": "image", "label": "Pixels", "node_id": "source"}],
        outputs=[{"node_id": producer, "port": "mask", "kind": "mask", "key": key, "label": key}
                 for key, producer in (("edges", "large"), ("detail", "small"), ("again", "large"))])
    result = _execute("graph_subgraph", definition)
    assert result.outputs["edges"].shape == (16, 20)
    assert result.outputs["detail"].shape == (8, 10)
    np.testing.assert_array_equal(result.outputs["edges"], result.outputs["again"])
    assert result.frames["detail"].data["spatial"]["current_shape"][:2] == [8, 10]
    assert result.frames["edges"].data["spatial"]["current_shape"][:2] == [16, 20]
    assert [step["id"] for step in result.runs[0]["trace"]].count("common") == 1
    assert [step["id"] for step in result.runs[0]["trace"]].count("large") == 1
    assert [item["node_id"] for item in result.runs[0]["outputs"]] == ["large", "small", "large"]


@pytest.mark.parametrize("preview", [True, False])
def test_nested_preview_error_does_not_invalidate_sibling_output(preview):
    body = GraphSpec(nodes=[
        build_graph_node("source_image", node_id="source"),
        build_graph_node("canny", node_id="edges"),
        build_graph_node("if_mask", node_id="blocked"),
        build_graph_node("const_bool", node_id="condition", params={"value": False}),
    ], edges=[new_graph_edge(*ports) for ports in (
        ("source", "image", "edges", "image"), ("edges", "mask", "blocked", "true_mask"),
        ("condition", "value", "blocked", "condition"),
    )])
    definition = publish_definition(body,
        inputs=[{"key": "image", "label": "Pixels", "kind": "image", "node_id": "source"}],
        outputs=[{"node_id": name, "port": "mask", "kind": "mask", "key": name, "label": name}
                 for name in ("edges", "blocked")])
    graph = GraphSpec(nodes=[
        build_graph_node("source_image", node_id="source"),
        build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition}),
        build_graph_node("result_output", node_id="out"),
        build_graph_node("preview_output", node_id="preview"),
        build_graph_node("if_mask", node_id="choice"),
        build_graph_node("const_bool", node_id="condition", params={"value": False}),
    ], edges=[new_graph_edge(*ports) for ports in (
        ("source", "image", "nested", "image"), ("nested", "edges", "choice", "false_mask"),
        ("nested", "blocked", "choice", "true_mask"), ("condition", "value", "choice", "condition"),
        ("choice", "mask", "out", "mask"), ("nested", "blocked", "preview", "mask"),
    )], output_binding=GraphOutputBinding(result_node_id="out", preview_node_id="preview" if preview else ""))
    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)
    assert frame.normalized_status() == CVResultStatus.OK, frame.issue_data()
    assert frame.mask is not None
    result = frame.metrics["compiled_result_outcome"]
    assert result["state"] in {"empty", "present"}
    assert result["preview_state"] == ("error" if preview else "absent")
    nested, = [step for step in trace if step["id"] == "nested"]
    run, = nested["nested_runs"]
    assert [step["id"] for step in run["trace"]].count("edges") == 1
    assert [step["id"] for step in run["trace"]].count("blocked") == int(preview)


def test_default_subgraph_and_exposed_arguments_execute_without_mutating_definition_or_source():
    frame = _frame()
    before = frame.image.copy()
    definition = default_definition()
    pinned = deepcopy(definition)
    result = _execute("graph_subgraph", definition, frame=frame, params={"arguments": {"gamma": 1.0}})
    np.testing.assert_array_equal(result.outputs["image"], before)
    assert len(result.runs) == 1 and result.runs[0]["status"] == "ok"
    assert result.frames["image"].data["source_identity"] == frame.data["source_identity"]
    assert definition == pinned
    np.testing.assert_array_equal(frame.image, before)


def test_outer_graph_accepts_composite_output_as_executed_result():
    definition = default_definition()
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"),
        build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition, "arguments": {"gamma": 1.0}}),
        build_graph_node("result_output", node_id="result")],
        edges=[new_graph_edge("source", "image", "nested", "image"), new_graph_edge("nested", "image", "result", "image")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    frame = _frame()
    result, trace = run_method_flow_on_frame_traced(frame, graph)
    assert result.normalized_status() == CVResultStatus.OK, result.issue_data()
    np.testing.assert_array_equal(result.image, frame.image)
    nested = next(entry for entry in trace if entry["id"] == "nested")
    assert nested["runtime_state"] == "executed"
    assert len(nested["nested_runs"]) == 1
    assert result.data["declared_result_kinds"] == ["image"]


def test_nested_python_repeat_uses_item_previous_and_stops_on_typed_output():
    definition = _python_definition('def process(inputs):\n    item = inputs["item"]\n    previous = item["previous"]\n    count = (previous or {}).get("count", 0) + 1\n    return {"image": inputs["image"], "values": {"count": count, "index": item["index"]}}\n')
    result = _execute("graph_repeat", definition, params={"max_iterations": 5,
        "stop_condition": {"path": "/count", "operator": "ge", "expected": 2}}, **_worker_kwargs())
    assert result.stop_reason == "condition"
    assert result.outputs["values"].value == {"count": 2, "index": 1}
    assert len(result.runs) == 2
    assert all(run["status"] == "ok" for run in result.runs)


def test_roi_python_receives_exact_crop_and_stable_object_identity():
    frame = _frame()
    definition = _python_definition('def process(inputs):\n    image, item = inputs["image"], inputs["item"]\n    return {"values": {"id": item["object_id"], "shape": list(image.shape[:2]), "pixel": int(image[0, 0, 0])}}\n', outputs=(("values", "values"),))
    result = _execute("roi_map", definition, frame=frame, detections=[{"id": "first", "bbox": [3, 4, 10, 12]}], **_worker_kwargs())
    payload = result.outputs["values"].value
    assert payload["schema"] == ROI_BATCH_SCHEMA
    item = payload["items"][0]
    assert item["outputs"]["values"] == {"id": "first", "shape": [8, 7], "pixel": int(frame.image[4, 3, 0])}
    assert item["roi"]["bbox"] == [3, 4, 10, 12]
    assert item["roi"]["coordinate_space"] == "input_image_px"
    assert item["roi"]["crop_spatial"]["current_to_base"] == [[1., 0., 3.], [0., 1., 4.], [0., 0., 1.]]
    assert payload["source_identity"] == frame.data["source_identity"]


def test_roi_nested_mask_stays_in_declared_crop_space_and_maps_once_to_parent():
    frame = _frame()
    result = _execute("roi_map", frame=frame, detections=[{"id": "roi", "bbox": [3, 4, 10, 12]}])
    item = result.outputs["values"].value["items"][0]
    assert item["outputs"]["mask"].shape == (8, 7)
    assert item["output_spatial"]["mask"]["current_shape"][:2] == [8, 7]
    matrix = np.array(item["output_spatial"]["mask"]["current_to_base"])
    np.testing.assert_array_equal(matrix @ np.array([0., 0., 1.]), [3., 4., 1.])


def test_empty_roi_batch_is_present_without_body_execution():
    result = _execute("roi_map", detections=[])
    assert result.outputs["values"].value["items"] == []
    assert result.runs == []
    assert result.frames["values"].data["source_identity"]["source_ref"] == "frozen-frame"


@pytest.mark.parametrize("policy", ["stop", "collect"])
def test_roi_error_policy_reports_outside_geometry_without_stale_outputs(policy):
    records = [{"id": "outside", "bbox": [100, 100, 120, 120]}, {"id": "valid", "bbox": [1, 1, 8, 8]}]
    if policy == "stop":
        with pytest.raises(CompositionFailure, match="no pixels"):
            _execute("roi_map", detections=records, params={"on_error": policy})
    else:
        result = _execute("roi_map", detections=records, params={"on_error": policy})
        items = result.outputs["values"].value["items"]
        assert items[0]["status"] == "error" and items[0]["outputs"] == {}
        assert items[1]["status"] == "ok" and "mask" in items[1]["outputs"]
        assert len(result.runs) == 1


def test_roi_duplicate_ids_and_source_mismatch_are_rejected_before_execution():
    records = [{"id": "same", "bbox": [1, 1, 8, 8]}, {"id": "same", "bbox": [2, 2, 9, 9]}]
    with pytest.raises(ValueError, match="Duplicate"):
        _execute("roi_map", detections=records)
    frame, other = _frame(), _frame("other-source")
    with pytest.raises(ValueError, match="incompatible source"):
        execute_composition("roi_map", {"definition": default_definition("roi_map")},
            {"image": frame.image, "detections": records[:1]}, {"image": frame, "detections": other})


def test_anonymous_roi_ids_are_stable_and_distinguish_duplicate_records():
    records = [{"bbox": [1, 1, 8, 8]}, {"bbox": [1, 1, 8, 8]}]
    first = _execute("roi_map", detections=records).outputs["values"].value["items"]
    second = _execute("roi_map", detections=records).outputs["values"].value["items"]
    ids = [item["object_id"] for item in first]
    assert ids == [item["object_id"] for item in second]
    assert len(set(ids)) == 2


@pytest.mark.parametrize("record_change, message", [
    ({"source_identity": {"source_ref": "other"}}, "source identity"),
    ({"spatial": {"spatial_generation": 99}}, "spatial coordinates"),
    ({"coordinate_space": "world_mm"}, "input_image_px"),
])
def test_explicit_record_provenance_is_checked_before_any_nested_body(record_change, message):
    budget = GraphBudget()
    records = [{"id": "good", "bbox": [1, 1, 8, 8]}, {"bbox": [1, 1, 8, 8], **record_change}]
    with pytest.raises(ValueError, match=message):
        _execute("roi_map", detections=records, budget=budget)
    assert budget.steps == 0


def test_explicit_id_cannot_collide_with_generated_anonymous_id_before_body_execution():
    raw = {"bbox": [1, 1, 8, 8], "bbox_format": "xyxy"}
    anonymous_id = _execute("roi_map", detections=[raw]).outputs["values"].value["items"][0]["object_id"]
    records = [raw, {"id": anonymous_id, "bbox": [2, 2, 9, 9]}]
    budget = GraphBudget()
    with pytest.raises(ValueError, match="Duplicate"):
        _execute("roi_map", detections=records, budget=budget)
    assert budget.steps == 0


def test_cancellation_and_depth_deadline_budgets_propagate_as_execution_outcomes():
    def cancelled():
        raise JobCancelled("stop requested")
    with pytest.raises(JobCancelled, match="stop requested"):
        _execute("graph_subgraph", checkpoint=cancelled)
    expired = GraphInvocation({}, GraphBudget(), time.monotonic() - 1)
    with pytest.raises(GraphBudgetExceeded, match="timeout"):
        _execute("graph_subgraph", invocation=expired)
    too_deep = GraphInvocation({}, GraphBudget(), time.monotonic() + 30, depth=4)
    with pytest.raises(GraphBudgetExceeded, match="depth"):
        _execute("graph_subgraph", invocation=too_deep)


@pytest.mark.parametrize("budget", [GraphBudget(max_steps=2), GraphBudget(max_pixels=1)])
def test_nested_work_uses_shared_step_and_pixel_limits(budget):
    with pytest.raises(GraphBudgetExceeded):
        _execute("graph_subgraph", budget=budget)


def test_roi_collected_output_bytes_are_bounded_without_returning_partial_success():
    with pytest.raises(GraphBudgetExceeded, match="32 MiB"):
        _execute("roi_map", detections=[{"bbox": [1, 1, 8, 8]}], budget=GraphBudget(max_result_bytes=32))


def test_repeat_trace_limit_reports_omission_without_truncating_execution():
    result = _execute("graph_repeat", params={"max_iterations": 66, "arguments": {"gamma": 1.0}})
    assert len(result.runs) == 64 and result.omitted == 2
    assert result.stop_reason == "iteration_limit"
    assert result.runs[-1]["index"] == 63


def test_nested_python_failure_keeps_failed_trace_and_returns_no_stale_payload():
    frame = _frame()
    frame.text = "stale text"
    definition = _python_definition('def process(inputs):\n    raise RuntimeError("nested deterministic failure")\n',
                                    outputs=(("text", "text"),), item=False)
    with pytest.raises(CompositionFailure, match="RuntimeError") as failed:
        _execute("graph_subgraph", definition, frame=frame, **_worker_kwargs())
    assert failed.value.runs[0]["status"] != "ok"
    assert failed.value.status.value == failed.value.runs[0]["status"]
    step = next(entry for entry in failed.value.runs[0]["trace"] if entry["id"] == "python")
    assert step["runtime_state"] == "error"
    assert not any(payload["available"] for payload in step["output_payloads"])
    assert frame.text == "stale text"


def test_two_nested_invocations_share_step_budget_and_keep_frozen_source():
    inner = default_definition()
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"),
        build_graph_node("graph_subgraph", node_id="nested", params={"definition": inner, "arguments": {"gamma": 1.0}}),
        build_graph_node("result_output", node_id="result")],
        edges=[new_graph_edge("source", "image", "nested", "image"), new_graph_edge("nested", "image", "result", "image")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    definition = publish_definition(graph,
        inputs=[{"key": "image", "label": "Input", "kind": "image", "node_id": "source"}],
        outputs=[{"key": "image", "label": "Output", "kind": "image", "port": "image", "node_id": "nested"}])
    result = _execute("graph_subgraph", definition)
    nested_step = next(step for step in result.runs[0]["trace"] if step["id"] == "nested")
    assert len(nested_step["nested_runs"]) == 1
    assert result.frames["image"].data["source_identity"]["source_ref"] == "frozen-frame"
    budget = GraphBudget(max_steps=4)
    with pytest.raises(GraphBudgetExceeded):
        _execute("graph_subgraph", definition, budget=budget)
    assert budget.steps == 5


def test_roi_collects_actual_nested_failure_and_continues_with_clean_next_result():
    definition = _python_definition('def process(inputs):\n    item = inputs["item"]\n    if item["object_id"] == "bad":\n        raise RuntimeError("bad object")\n    return {"values": {"id": item["object_id"]}}\n', outputs=(("values", "values"),))
    result = _execute("roi_map", definition, detections=[{"id": "bad", "bbox": [1, 1, 8, 8]},
        {"id": "good", "bbox": [2, 2, 9, 9]}], params={"on_error": "collect"}, **_worker_kwargs())
    bad, good = result.outputs["values"].value["items"]
    assert bad["status"] == "error" and bad["outputs"] == {}
    assert good["status"] == "ok" and good["outputs"] == {"values": {"id": "good"}}
    assert len(result.runs) == 2
    assert result.runs[0]["status"] != "ok" and result.runs[1]["status"] == "ok"


def test_nested_worker_invalid_declared_output_type_cannot_reuse_input_image():
    definition = _python_definition('def process(inputs):\n    return {"image": "not a raster"}\n', outputs=(("image", "image"),), item=False)
    with pytest.raises(CompositionFailure) as failed:
        _execute("graph_subgraph", definition, **_worker_kwargs())
    assert failed.value.runs[0]["status"] == CVResultStatus.USER_CONFIG_ERROR.value
    step = next(entry for entry in failed.value.runs[0]["trace"] if entry["id"] == "python")
    assert step["runtime_state"] == "error"
    assert not any(payload["available"] for payload in step["output_payloads"])


def test_cancellation_during_actual_nested_python_worker_propagates_without_error_conversion(monkeypatch):
    from screen_selector.cv.programmable import code_process
    started = []
    execute = code_process.execute_code

    def observed_execute(*args, **kwargs):
        started.append(time.monotonic())
        return execute(*args, **kwargs)

    def cancel_after_worker_started():
        if started and time.monotonic() - started[0] > 0.25:
            raise JobCancelled("nested worker stop")

    monkeypatch.setattr(code_process, "execute_code", observed_execute)
    definition = _python_definition('def process(inputs):\n    import time\n    time.sleep(4)\n    return {"image": inputs["image"]}\n', outputs=(("image", "image"),), item=False)
    with pytest.raises(JobCancelled, match="nested worker stop"):
        _execute("graph_subgraph", definition, checkpoint=cancel_after_worker_started, **_worker_kwargs())
    assert started
    assert time.monotonic() - started[0] < 3.0
