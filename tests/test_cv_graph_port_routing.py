"""Editing, compiling, tracing and executing typed CV graph ports together."""

import sys
from itertools import permutations
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
    build_selection_clipboard_package, clipboard_text_to_package, package_to_clipboard_text, paste_clipboard_package,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.edit_ops import (
    connect_graph_nodes, move_graph_edge, ordered_input_edges, reconnect_graph_edge, update_graph_node,
)
from screen_selector.cv.pipeline.method_graph_ui.history import MethodFlowHistory
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding, GraphSpec, GraphSpecDecodeError, deserialize_graph_spec, deserialize_graph_spec_strict,
    new_graph_edge, serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec
from screen_selector.cv.pipeline.runtime_inspection_projection import build_cv_runtime_trace_snapshot
from screen_selector.cv.programmable.contracts import (
    ContractError, default_params, publish_source, validate_published_source,
)


def _graph(*middle):
    return GraphSpec(
        nodes=[build_graph_node("source_image", node_id="src"), *middle,
               build_graph_node("result_output", node_id="out")],
        output_binding=GraphOutputBinding(result_node_id="out"),
    )


def _run(graph):
    restored = deserialize_graph_spec(serialize_graph_spec(graph))
    report = analyze_graph_spec(restored)
    assert report.compatible, report.issues
    return run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 15, np.uint8)), restored,
        panel=SimpleNamespace(_allow_custom_execution=True), python_executable=sys.executable,
    )


def _connect(graph, source, target, key):
    return connect_graph_nodes(graph, source_node_id=source, source_port_key="image",
                               target_node_id=target, target_port_key=key)


def _mean_graph():
    graph = _graph(
        build_graph_node("preprocess_brightness_contrast", node_id="a", params={"alpha": 1.0, "beta": 30}),
        build_graph_node("preprocess_brightness_contrast", node_id="b", params={"alpha": 1.0, "beta": 90}),
        build_graph_node("merge_image", node_id="avg"),
    )
    for branch in ("a", "b"):
        assert _connect(graph, "src", branch, "image").ok
    for branch in ("src", "a", "b"):
        assert _connect(graph, branch, "avg", "images").ok
    assert _connect(graph, "avg", "out", "image").ok
    return graph


def test_industrial_template_match_uses_reference_ref_without_a_gui_template_port():
    graph = GraphSpec(
        cv_mode="industrial",
        nodes=[build_graph_node(kind, node_id=key, cv_mode="industrial")
               for kind, key in [("source_image", "src"), ("template_match", "match"), ("result_output", "out")]],
        edges=[new_graph_edge("src", "image", "match", "image"),
               new_graph_edge("match", "detections", "out", "detections")],
        output_binding=GraphOutputBinding(result_node_id="out"),
    )
    graph.nodes[1].params["reference_ref"] = "object"
    report = analyze_graph_spec(graph)
    assert report.compatible, report.issues
    assert report.node_reports["match"].required_input_ports == {"image"}


def test_three_branches_are_weighted_equally_and_inspected_individually():
    graph = _mean_graph()
    assert not _connect(graph, "a", "avg", "images").ok
    assert not _connect(graph, "src", "out", "image").ok
    frame, trace = _run(graph)
    assert not frame.issue_data()
    np.testing.assert_array_equal(frame.image, 55)
    row = next(item for item in trace if item["id"] == "avg")
    assert {p["debug"]["source_node_id"] for p in row["input_payloads"]} == {"src", "a", "b"}
    snapshot = build_cv_runtime_trace_snapshot(
        SimpleNamespace(_pipeline_frame=frame, _pipeline_step_previews=trace), expected_source="graph",
    )
    stage = next(s for s in snapshot.stages if s.stage_id == "avg")
    assert len({p.port_key for p in stage.payloads}) == 4


def test_repeated_threshold_nodes_keep_numeric_metrics_by_id():
    from ai_agent.adapters.cv_workflow import _frame_evidence

    graph = _graph(*(build_graph_node("threshold_mask", node_id=key, params={"method": "fixed", "threshold": t})
                     for key, t in (("dark", 10), ("middle", 15), ("light", 20))),
                   build_graph_node("merge_mask", node_id="max"))
    for order, key in enumerate(("dark", "middle", "light")):
        graph.edges.extend([new_graph_edge("src", "image", key, "image"),
                            new_graph_edge(key, "mask", "max", "masks", input_order=order)])
    graph.edges.append(new_graph_edge("max", "mask", "out", "mask"))
    frame, _ = _run(graph)
    evidence = _frame_evidence(frame, SimpleNamespace())
    metric = "industrial.threshold_mask.mask_pixels"
    assert {node_id: row[metric] for node_id, row in evidence["numeric_metrics_by_node"].items()} == {
        "dark": 144, "middle": 0, "light": 0}
    assert "threshold_mask." + metric not in evidence["numeric_metrics"]


def test_disabled_and_missing_producers_have_distinct_meaning():
    graph = _mean_graph()
    graph.nodes[2].enabled = False
    frame, _ = _run(graph)
    np.testing.assert_array_equal(frame.image, 30)
    graph.nodes.pop(2)
    report = analyze_graph_spec(graph)
    assert not report.compatible
    assert any('missing source node "b"' in issue for issue in report.issues)


def test_connection_dialog_offers_free_slots_and_lists_but_skips_exact_duplicates():
    from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.graph_edit_tools import (
        MethodFlowGraphEditMethods,
    )

    graph = _mean_graph()
    graph.nodes.append(build_graph_node("image_blend", node_id="blend"))
    assert _connect(graph, "src", "blend", "image_a").ok
    graph.edges = [edge for edge in graph.edges if (edge.source_node_id, edge.target_node_id) != ("src", "avg")]
    source = graph.nodes[0]
    choices = []

    def choose_node(*, nodes, require_outputs=False, **kwargs):
        if require_outputs:
            return source
        choices.append([node.id for node in nodes])
        return nodes[-1]

    def choose_port(*, ports, **kwargs):
        if ports is source.outputs:
            return ports[0]
        choices.append([p.key for p in ports])
        return None

    host = SimpleNamespace(
        _capture_graph_mutation_base=lambda: (graph, None),
        _choose_node=choose_node, _choose_port=choose_port,
    )
    MethodFlowGraphEditMethods._on_connect_nodes_clicked(host)
    assert choices == [["avg", "blend"], ["image_b"]]
    assert _connect(graph, "src", "avg", "images").ok
    choices.clear()
    MethodFlowGraphEditMethods._on_connect_nodes_clicked(host)
    assert choices == [["blend"], ["image_b"]]


def _code(source):
    params = publish_source(default_params("python_code"), source)
    params["trusted_code"] = True
    return build_graph_node("python_code", node_id="script", params=params)


def _copy_graph(graph, destination=None):
    package = build_selection_clipboard_package(graph, node_ids=[n.id for n in graph.nodes])
    package.edges.reverse()
    destination = destination or _graph()
    result = paste_clipboard_package(destination, clipboard_text_to_package(package_to_clipboard_text(package)))
    assert result.ok, result.message
    assert len(result.edges) == len(package.edges)
    return destination, result.node_id_map


def test_input_order_survives_every_id_permutation_copy_and_undo(monkeypatch):
    from screen_selector.cv.programmable import code_process

    calls = []

    def observe(source, inputs, **kwargs):
        frames = inputs["frames"]
        calls.append([(f.shape[0], int(f[0, 0, 0])) for f in frames])
        return {"picture": frames[0].copy()}

    monkeypatch.setattr(code_process, "execute_code", observe)
    for high, small, low in permutations(("a", "m", "z")):
        graph = _graph(
            build_graph_node("preprocess_brightness_contrast", node_id=high, params={"alpha": 1.0, "beta": 80}),
            build_graph_node("preprocess_resize", node_id=small, params={"mode": "scale", "scale": 0.5}),
            build_graph_node("preprocess_brightness_contrast", node_id=low, params={"alpha": 1.0, "beta": 20}),
            _code('INPUTS = {"frames": "image+"}\nOUTPUTS = {"picture": "image"}\n'
                  'def process(inputs): return {"picture": inputs["frames"][0]}'),
        )
        for source in (high, small, low):
            assert _connect(graph, "src", source, "image").ok
            assert _connect(graph, source, "script", "frames").ok
        graph.edges.append(new_graph_edge("script", "picture", "out", "image"))
        copy, mapping = _copy_graph(graph)
        frame, _ = _run(copy)
        assert not frame.issue_data()
        assert calls[-1] == [(12, 95), (6, 15), (12, 35)]
        np.testing.assert_array_equal(frame.image, 95)

    second, ids = _copy_graph(copy)
    script = ids[mapping["script"]]
    order = ordered_input_edges(second, script, "frames")
    history = MethodFlowHistory()
    history.reset(second)
    before = compile_graph_spec(second).plan_digest
    assert move_graph_edge(second, order[-1].id, 0).ok
    assert history.record(second, message="Reorder")
    assert compile_graph_spec(second).plan_digest != before
    np.testing.assert_array_equal(_run(second)[0].image, 35)
    np.testing.assert_array_equal(_run(history.undo())[0].image, 95)


def _saved_as_030(graph, edges):
    """The same graph as programs before ``input_order`` wrote it."""
    saved = serialize_graph_spec(graph)
    return {**saved, "schema_version_semver": "0.3.0",
            "edges": [{k: v for k, v in edge.items() if k != "input_order"} for edge in edges(saved["edges"])]}


@pytest.mark.parametrize("read", [deserialize_graph_spec, deserialize_graph_spec_strict])
def test_graph_saved_without_input_order_keeps_the_order_of_its_wires(read):
    graph = _mean_graph()
    current = serialize_graph_spec(graph)
    assert serialize_graph_spec(read(_saved_as_030(graph, lambda edges: edges))) == current

    turned = read(_saved_as_030(graph, lambda edges: edges[::-1]))
    assert ([edge.source_node_id for edge in ordered_input_edges(turned, "avg", "images")]
            == [edge.source_node_id for edge in ordered_input_edges(graph, "avg", "images")][::-1])
    # Only that version is converted: a current graph must name every position itself.
    with pytest.raises(GraphSpecDecodeError):
        read({**_saved_as_030(graph, lambda edges: edges), "schema_version_semver": current["schema_version_semver"]})


def test_saved_processing_converts_its_older_graph():
    from screen_selector.cv.deferred_binding import FORMAT, validate_binding

    graph = _mean_graph()
    binding = dict(format=FORMAT, mode="Pipeline", ui_mode="pipeline_graph", cv_mode="general",
                   params={}, pipeline={}, graph=serialize_graph_spec(graph), full_image=False)
    older = {**binding, "graph": _saved_as_030(graph, lambda edges: edges)}
    assert validate_binding(older) == binding


def test_input_order_rewire_and_disabled_slots():
    graph = _mean_graph()
    slot = ordered_input_edges(graph, "avg", "images")[1]
    slot.enabled = False
    assert [edge.input_order for edge in compile_graph_spec(graph).edges if edge.target_node_id == "avg"] == [0, 2]
    graph.nodes.append(build_graph_node("preprocess_grayscale", node_id="other"))
    assert _connect(graph, "src", "other", "image").ok
    result = reconnect_graph_edge(graph, slot.id, source_node_id="other", source_port_key="image",
                                  target_node_id="avg", target_port_key="images")
    assert result.ok and not result.edge.enabled and result.edge.input_order == 1
    assert result.edge.id == slot.id
    result.edge.enabled = True
    assert [edge.source_node_id for edge in compile_graph_spec(graph).edges
            if edge.target_node_id == "avg"] == ["src", "other", "b"]


def test_paste_preserves_disabled_wires_contours_modes_and_preview_binding():
    graph = _graph(
        build_graph_node("preprocess_grayscale", node_id="a"),
        build_graph_node("canny", node_id="b"),
        build_graph_node("extract_contours", node_id="shapes"),
        build_graph_node("preview_output", node_id="first"),
        build_graph_node("preview_output", node_id="second"),
    )
    graph.output_binding = GraphOutputBinding("out", "second")
    assert _connect(graph, "src", "a", "image").ok
    assert _connect(graph, "a", "b", "image").ok
    graph.edges.extend([
        new_graph_edge("src", "image", "b", "image", enabled=False, input_order=1),
        new_graph_edge("src", "image", "first", "image"),
        new_graph_edge("a", "image", "second", "image"),
        new_graph_edge("b", "mask", "shapes", "mask"),
        new_graph_edge("src", "image", "shapes", "image", enabled=False),
        new_graph_edge("shapes", "contours", "out", "contours"),
    ])
    copy, mapping = _copy_graph(graph)
    assert copy.output_binding == GraphOutputBinding("out", mapping["second"])
    assert compile_graph_spec(copy).compatible
    assert [(edge.source_node_id, edge.enabled) for edge in ordered_input_edges(copy, mapping["b"], "image")] == [
        (mapping["a"], True), ("src", False),
    ]
    assert ordered_input_edges(copy, mapping["shapes"], "mask")[0].enabled
    assert not ordered_input_edges(copy, mapping["shapes"], "image")[0].enabled
    destination = _graph(build_graph_node("preview_output", node_id="mine"))
    destination.output_binding = GraphOutputBinding("out", "mine")
    assert _copy_graph(graph, destination)[0].output_binding.preview_node_id == "mine"


def test_failed_mask_does_not_run_contours_on_the_original_image():
    from ai_agent.adapters.cv import CVAgentAdapter, _build_runtime_trace_summary
    from screen_selector.cv.programmable.failure_evidence import project_frame_code_failures

    graph = _graph(_code("""OUTPUTS = {"voted": "mask"}
def process(inputs):
    raise ValueError("private message")
"""), build_graph_node("extract_contours", node_id="shapes"))
    graph.edges = [new_graph_edge("src", "image", "script", "image"),
                   new_graph_edge("script", "voted", "shapes", "mask"),
                   new_graph_edge("shapes", "contours", "out", "contours")]
    frame, trace = _run(graph)
    shapes = next(row for row in trace if row["id"] == "shapes")
    assert shapes["runtime_state"] == "error"
    assert shapes["debug"]["missing_required_ports"] == ["mask"]
    panel = SimpleNamespace(_pipeline_frame=frame, _pipeline_step_previews=trace)
    summary, _, error = _build_runtime_trace_summary(panel, None, adapter_key="cv")
    assert error is None and summary["issue_steps"] >= 2
    projected = CVAgentAdapter(panel).tool_output("cv.summarize_runtime_trace", {"runtime_trace_summary": summary})
    assert projected["code_failures"] == project_frame_code_failures(frame)
    assert projected["code_failures"][0]["step_id"] == "script"
    assert "private message" not in str(projected)


def test_python_multi_port_receives_a_list_in_authored_order_and_keeps_null_values():
    graph = _graph(
        build_graph_node("preprocess_brightness_contrast", node_id="bright", params={"alpha": 1.0, "beta": 30}),
        build_graph_node("python_code", node_id="data", params=_code("""INPUTS = {}
OUTPUTS = {"z": "values", "a": "values"}
def process(inputs):
    return {"a": None, "z": [0, False]}""").params),
        _code("""INPUTS = {"frames": "image+", "measurements": "values+", "missing": "mask*"}
OUTPUTS = {"picture": "image", "summary": "text"}
def process(inputs):
    assert "missing" not in inputs
    assert inputs["measurements"] == [[0, False], None]
    frames = inputs["frames"]
    return {"picture": frames[1] - frames[0], "summary": str(len(frames))}"""),
    )
    graph.edges = [
        new_graph_edge("src", "image", "bright", "image"),
        new_graph_edge("data", "z", "script", "measurements"),
        new_graph_edge("data", "a", "script", "measurements", input_order=1),
        new_graph_edge("script", "picture", "out", "image"),
        new_graph_edge("script", "summary", "out", "text"),
    ]
    script = graph.nodes[3]
    assert all(port.multi_input for port in script.inputs)
    assert not analyze_graph_spec(graph).compatible
    assert _connect(graph, "src", "script", "frames").ok
    assert _connect(graph, "bright", "script", "frames").ok
    frame, trace = _run(graph)
    assert not frame.issue_data()
    np.testing.assert_array_equal(frame.image, 30)
    assert frame.text == "2"
    assert len(next(row for row in trace if row["id"] == "script")["input_payloads"]) == 4


def test_code_ports_with_repeated_kinds_route_independently_across_resolutions():
    graph = _graph(
        build_graph_node("preprocess_resize", node_id="small", params={"mode": "scale", "scale": 0.5}),
        _code("""INPUTS = {"full": "image", "thumbnail": "image", "roi": "mask?"}
OUTPUTS = {"bright": "image", "dark": "image", "first": "mask", "second": "mask"}
def process(inputs):
    assert set(inputs) == {"full", "thumbnail"}
    assert inputs["thumbnail"].shape[:2] == (6, 6)
    src = inputs["full"]
    return {"bright": src + 30, "dark": src - 10,
            "first": src[:, :, 0] + 42, "second": src[:, :, 1] + 12}"""),
        build_graph_node("merge_mask", node_id="max"),
        build_graph_node("merge_image", node_id="avg"),
    )
    graph.edges = [
        new_graph_edge("src", "image", "small", "image"),
        new_graph_edge("small", "image", "script", "thumbnail"),
        new_graph_edge("src", "image", "script", "full"),
        new_graph_edge("script", "bright", "avg", "images"),
        new_graph_edge("script", "dark", "avg", "images", input_order=1),
        new_graph_edge("script", "first", "max", "masks"),
        new_graph_edge("script", "second", "max", "masks", input_order=1),
        new_graph_edge("avg", "image", "out", "image"),
        new_graph_edge("max", "mask", "out", "mask"),
    ]
    frame, trace = _run(graph)
    assert not frame.issue_data()
    np.testing.assert_array_equal(frame.image, 25)
    np.testing.assert_array_equal(frame.mask, 57)
    assert frame.mask.shape == (12, 12)
    stage = next(s for s in trace if s["id"] == "script")
    assert stage["io"] == "full, thumbnail, roi -> bright, dark, first, second"
    assert {p["port_key"] for p in stage["output_payloads"]} == {"bright", "dark", "first", "second"}


def test_adapter_suggestions_follow_only_active_producers_of_the_named_inputs():
    from screen_selector.cv.pipeline.method_graph_ui.adapter_suggestions import suggest_connection_adapter_candidates

    graph = _graph(_code("""INPUTS = {"frame": "image", "edges": "mask"}
def process(inputs): return {"image": inputs["frame"]}"""))
    assert _connect(graph, "src", "script", "frame").ok
    target = {"target_node_id": "script", "target_port_key": "edges"}
    candidates = suggest_connection_adapter_candidates(graph, **target)
    assert any(item.node_type == "canny" and item.source_node_id == "src" for item in candidates)
    graph.nodes[0].enabled = False
    assert not suggest_connection_adapter_candidates(graph, **target)


def test_repair_uses_named_value_output_and_keeps_dormant_wires():
    from screen_selector.cv.pipeline.method_graph_ui.recovery import apply_graph_repair, suggest_graph_repairs

    node = _code("""INPUTS = {}
OUTPUTS = {"score": "values"}
def process(inputs): return {"score": 0}""")
    graph = _graph(node, build_graph_node("canny", node_id="edges", enabled=False))
    graph.edges = [new_graph_edge("src", "image", "edges", "image")]
    repairs = suggest_graph_repairs(graph)
    assert not any(item.kind == "remove_invalid_edges" for item in repairs)
    repair = next(item for item in repairs if item.kind == "ensure_result_output")
    assert repair.metadata["source_port_key"] == "score"
    assert apply_graph_repair(graph, repair).ok
    assert graph.edges[-1].target_port_key == "values"
    assert analyze_graph_spec(graph).compatible


def test_linear_import_keeps_unique_python_bindings_without_guessing_same_kind_slots():
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

    node = _code("""INPUTS = {"frame": "image?", "one": "mask", "two": "mask"}
OUTPUTS = {"low": "mask", "high": "mask", "score": "values"}
def process(inputs): return {}""")
    graph = pipeline_spec_to_graph_spec(PipelineSpec(steps=[
        StepSpec(id="edges", type="canny", params={}),
        StepSpec(id="script", type="python_code", params=node.params),
    ]))
    assert [edge.target_port_key for edge in graph.edges if edge.target_node_id == "script"] == ["frame"]
    assert [edge.source_port_key for edge in graph.edges if edge.source_node_id == "script"] == ["score"]
    assert analyze_graph_spec(graph).node_reports["script"].required_input_ports == {"one", "two"}


def test_publishing_updates_keys_keeps_connections_and_diagnoses_stale_keys():
    node = _code("def process(inputs): return inputs")
    graph = _graph(node)
    assert _connect(graph, "src", "script", "image").ok
    assert _connect(graph, "script", "out", "image").ok
    original = list(graph.edges)
    source = """raise RuntimeError('Never execute when inspecting ports')
INPUTS: dict = {"image": "image", "right": "image", "area": "mask?"}
OUTPUTS = {"new_result": "image"}
def process(inputs): return {"new_result": inputs["image"]}"""
    params = publish_source(node.params, source)
    assert validate_published_source(params) == source
    assert update_graph_node(graph, "script", params=params).ok
    assert [p.key for p in node.inputs] == ["image", "right", "area"]
    assert [p.key for p in node.outputs] == ["new_result"]
    assert graph.edges == original
    report = analyze_graph_spec(graph)
    assert not report.compatible
    script = report.node_reports["script"]
    assert script.required_input_ports - script.connected_input_ports == {"right"}
    assert script.optional_input_ports == {"area"}
    assert any("image" in issue for issue in script.issues)
    graph.edges[-1].source_port_key = "new_result"
    assert _connect(graph, "src", "script", "right").ok
    assert analyze_graph_spec(graph).compatible


@pytest.mark.parametrize("line", [
    "INPUTS = dict(a='image')", "INPUTS = {'x': 'mask', 'x': 'image'}",
    "OUTPUTS = {}", "OUTPUTS = {'area': 'mask+'}", "OUTPUTS = {'area': 'mask?'}", "INPUTS = {'x': 'unknown'}",
    "INPUTS = {}\nINPUTS = {}", "OUTPUTS = {**other}",
])
def test_bad_code_declarations_do_not_publish(line):
    with pytest.raises(ContractError):
        publish_source({}, line + "\ndef process(inputs): return inputs")
