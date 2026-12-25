from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.methods.core import registry as method_registry
from screen_selector.cv.methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVResult,
    CVResultStatus,
)
from screen_selector.cv.methods.gui_features import method as gui_methods
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import (
    FRAME_SOURCE_IDENTITY_DATA_KEY,
    run_method_flow_on_frame_traced,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    deserialize_graph_spec,
    new_graph_edge,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec


def _patch() -> np.ndarray:
    patch = np.zeros((18, 22, 3), dtype=np.uint8)
    cv2.rectangle(patch, (2, 3), (19, 15), (230, 230, 230), -1)
    cv2.line(patch, (5, 6), (16, 12), (0, 0, 0), 2)
    cv2.circle(patch, (15, 6), 2, (40, 40, 40), -1)
    return patch


def _template_graph(*, path: str = "", with_reference: bool = True) -> GraphSpec:
    matcher = build_graph_node("template_match", node_id="match")
    matcher.params.update({"template_path": path, "threshold": 0.98, "top_k": 5})
    crop = build_graph_node("preprocess_crop_pad", node_id="reference-branch")
    crop.params.update({"left": 20, "top": 18, "right": 78, "bottom": 44})
    edges = [
        new_graph_edge("source", "image", "match", "image"),
        new_graph_edge("source", "image", "reference-branch", "image"),
        new_graph_edge("match", "detections", "result", "detections"),
    ]
    if with_reference:
        edges.append(new_graph_edge("reference-branch", "image", "match", "template"))
    return GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            crop,
            matcher,
            build_graph_node("result_output", node_id="result"),
        ],
        edges=edges,
        output_binding=GraphOutputBinding(result_node_id="result"),
    )


def test_graph_reference_port_survives_serialization_and_keeps_own_source_and_shape(
    monkeypatch, tmp_path,
) -> None:
    patch = _patch()
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    image[18:36, 20:42] = patch
    image[42:60, 70:92] = patch
    wrong_path = tmp_path / "wrong.png"
    assert cv2.imwrite(str(wrong_path), np.full((11, 13, 3), 255, dtype=np.uint8))

    crop_method = method_registry.get_method_by_step_type("preprocess_crop_pad")
    assert crop_method is not None
    original_run = crop_method.run_node_result

    def changed_reference_source(frame, params, *, context):
        result = original_run(frame, params, context=context)
        result.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
            "canonical_source_ref": "reference-b",
            "source_revision": 2,
        }
        return result

    monkeypatch.setattr(crop_method, "run_node_result", changed_reference_source)
    graph = deserialize_graph_spec(serialize_graph_spec(_template_graph(path=str(wrong_path))))
    assert analyze_graph_spec(graph).compatible
    assert compile_graph_spec(graph).compatible
    frame = CVFrame.from_roi_image(image)
    frame.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
        "canonical_source_ref": "target-a",
        "source_revision": 1,
    }

    output, trace = run_method_flow_on_frame_traced(frame, graph)

    assert output.detections is not None and len(output.detections) >= 2
    method_trace = next(entry for entry in trace if entry["id"] == "match")
    assert method_trace["runtime_state"] == "executed"
    assert method_trace["debug"]["source_identity_by_reference_port"] == {
        "template": {"canonical_source_ref": "reference-b", "source_revision": "2"}
    }
    payloads = {item["port_key"]: item for item in method_trace["input_payloads"]}
    assert payloads["image"]["debug"]["shape"] == (80, 120, 3)
    assert payloads["template"]["debug"]["shape"] == (18, 22, 3)
    assert output.metrics["template_match.template_source"] == "graph:template"

    # Change only the authored reference crop and rerun the serialized graph.
    changed = deserialize_graph_spec(serialize_graph_spec(graph))
    next(node for node in changed.nodes if node.id == "reference-branch").params["left"] = 21
    changed_output, _ = run_method_flow_on_frame_traced(frame, changed)
    assert changed_output.metrics.get("template_match.template_source") == "graph:template"
    assert changed_output.detections[0]["width"] == 21
    assert output.detections[0]["width"] == 22


@pytest.mark.parametrize(
    ("step_type", "port", "path_param"),
    [
        ("template_match", "template", "template_path"),
        ("feature_match", "reference", "reference_path"),
        ("before_after_diff", "reference", "reference_path"),
        ("align_to_reference", "reference", "reference_path"),
    ],
)
def test_reference_required_by_graph_when_no_path_or_edge(step_type, port, path_param):
    node = build_graph_node(step_type, node_id="method")
    assert [item.key for item in node.inputs] == ["image", port]
    assert node.inputs[1].optional
    graph = GraphSpec(
        nodes=[build_graph_node("source_image", node_id="source"), node,
               build_graph_node("result_output", node_id="result")],
        edges=[
            new_graph_edge("source", "image", "method", "image"),
            new_graph_edge(
                "method", "image" if step_type == "align_to_reference" else "detections",
                "result", "image" if step_type == "align_to_reference" else "detections",
            ),
        ],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )
    report = analyze_graph_spec(graph)
    assert port in report.node_reports["method"].required_input_ports
    assert any(port in issue for issue in report.node_reports["method"].issues)
    node.params[path_param] = "chosen.png"
    report = analyze_graph_spec(graph)
    assert port not in report.node_reports["method"].required_input_ports
    assert not report.node_reports["method"].issues


@pytest.mark.parametrize(
    ("step_type", "port", "path_param"),
    [
        ("template_match", "template", "template_path"),
        ("feature_match", "reference", "reference_path"),
        ("before_after_diff", "reference", "reference_path"),
        ("align_to_reference", "reference", "reference_path"),
    ],
)
def test_connected_invalid_reference_never_falls_back_to_path(
    tmp_path, step_type, port, path_param,
):
    path = tmp_path / "valid.png"
    assert cv2.imwrite(str(path), np.zeros((32, 32, 3), dtype=np.uint8))
    method = method_registry.get_method_by_step_type(step_type)
    assert method is not None
    frame = CVFrame.from_roi_image(np.zeros((32, 32, 3), dtype=np.uint8))
    result = method.run_node_result(
        frame,
        {path_param: str(path)},
        context=CVExecutionContext(
            mode=CVExecutionMode.PIPELINE,
            connected_inputs={"image": frame.working_image, port: None},
        ),
    )
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.normalized_issues()[0].code == "reference_input_invalid"


@pytest.mark.parametrize(
    ("step_type", "port", "path_param", "algorithm"),
    [
        ("template_match", "template", "template_path", "template_match"),
        ("feature_match", "reference", "reference_path", "feature_match"),
        ("before_after_diff", "reference", "reference_path", "before_after_diff"),
        ("align_to_reference", "reference", "reference_path", "align_to_reference"),
    ],
)
def test_named_connected_reference_wins_over_explicit_path(
    monkeypatch, tmp_path, step_type, port, path_param, algorithm,
) -> None:
    path = tmp_path / "different.png"
    assert cv2.imwrite(str(path), np.zeros((12, 12, 3), dtype=np.uint8))
    target = np.zeros((12, 12, 3), dtype=np.uint8)
    reference = np.full((12, 12, 3), 73, dtype=np.uint8)
    captured = {}

    def fake_algorithm(*args, **kwargs):
        captured["reference"] = args[0] if algorithm == "before_after_diff" else args[1]
        if algorithm == "template_match":
            return [], np.zeros(target.shape[:2], dtype=np.uint8), {}
        if algorithm == "feature_match":
            return [], {}
        if algorithm == "before_after_diff":
            return np.zeros(target.shape[:2], dtype=np.uint8), [], [], {}
        return target.copy(), np.eye(3, dtype=np.float64), {}

    monkeypatch.setattr(gui_methods, algorithm, fake_algorithm)
    method = method_registry.get_method_by_step_type(step_type)
    assert method is not None
    result = method.run_node_result(
        CVFrame.from_roi_image(target),
        {path_param: str(path)},
        context=CVExecutionContext(
            mode=CVExecutionMode.PIPELINE,
            connected_inputs={"image": target, port: reference},
        ),
    )
    assert result.normalized_status() in (CVResultStatus.OK, CVResultStatus.OK_EMPTY)
    assert captured["reference"] is reference
    assert result.metrics["template_source" if port == "template" else "reference_source"] == f"graph:{port}"


def test_graph_connected_empty_reference_fails_even_with_valid_path(monkeypatch, tmp_path) -> None:
    path = tmp_path / "template.png"
    assert cv2.imwrite(str(path), _patch())
    crop_method = method_registry.get_method_by_step_type("preprocess_crop_pad")
    assert crop_method is not None
    monkeypatch.setattr(
        crop_method,
        "run_node_result",
        lambda frame, params, *, context: CVResult.failure(
            "Reference branch failed", status=CVResultStatus.USER_CONFIG_ERROR,
            code="reference_branch_failed",
        ),
    )
    graph = _template_graph(path=str(path))
    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((80, 120, 3), dtype=np.uint8)), graph,
    )
    method_trace = next(entry for entry in trace if entry["id"] == "match")
    assert method_trace["runtime_state"] == "error"
    assert method_trace["debug"]["issues"][0]["code"] == "reference_input_invalid"
    assert frame.metrics.get("template_match.template_source") is None


@pytest.mark.parametrize(
    ("step_type", "legacy_key"),
    [
        ("template_match", "template_image"),
        ("feature_match", "reference_image"),
        ("before_after_diff", "before_image"),
        ("align_to_reference", "reference_image"),
    ],
)
def test_linear_step_does_not_resolve_implicit_artifact_reference(step_type, legacy_key) -> None:
    image = np.zeros((12, 12, 3), dtype=np.uint8)
    method = method_registry.get_method_by_step_type(step_type)
    assert method is not None
    result = method.run_as_step(
        image, {}, {"artifacts": {legacy_key: image.copy()}},
    )
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.normalized_issues()[0].code in {"template_missing", "reference_missing"}


def test_zero_values_reach_template_and_diff_algorithms(monkeypatch, tmp_path) -> None:
    path = tmp_path / "reference.png"
    assert cv2.imwrite(str(path), np.zeros((8, 8, 3), dtype=np.uint8))
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    captured = {}

    def fake_match(img, template, **kwargs):
        captured["match"] = kwargs
        return [], np.zeros(img.shape[:2], dtype=np.uint8), {}

    def fake_diff(before, after, **kwargs):
        captured["diff"] = kwargs
        return np.zeros(after.shape[:2], dtype=np.uint8), [], [], {}

    monkeypatch.setattr(gui_methods, "template_match", fake_match)
    monkeypatch.setattr(gui_methods, "before_after_diff", fake_diff)
    gui_methods.TemplateMatchCVMethod().run(
        None, image, {"template_path": str(path), "threshold": 0, "nms_iou": 0}
    )
    gui_methods.BeforeAfterDiffCVMethod().run(
        None, image, {"reference_path": str(path), "threshold": 0}
    )
    assert captured["match"]["threshold"] == 0.0
    assert captured["match"]["nms_iou"] == 0.0
    assert captured["diff"]["threshold"] == 0.0
