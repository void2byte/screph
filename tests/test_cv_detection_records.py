"""Object records survive model selection, graph filtering and real Python IPC."""

import copy
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from vision.cv_algorithms import segmentation
from vision.cv_algorithms.detection_records import FILTER_DEFAULTS, copy_detection_records, filter_detections
from screen_selector.cv.methods.seg_yolo.method import YoloSegCVMethod
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from screen_selector.cv.pipeline.method_graph_ui.snippets import build_method_flow_snippet_package
from screen_selector.cv.programmable.contracts import default_params, publish_source
from screen_selector.cv.result_store.package_writer import build_returned_data_projection


class _Tensor:
    def __init__(self, data):
        self.data = np.asarray(data, dtype=np.float32)

    def cpu(self):
        return self

    def numpy(self):
        return self.data

    def __len__(self):
        return len(self.data)


class _Masks:
    def __init__(self, masks):
        self.data = _Tensor(masks)

    def __len__(self):
        return len(self.data)


def _prediction():
    masks = np.zeros((3, 20, 20), np.float32)
    masks[0, 1:5, 1:5] = 1
    masks[1, 8:13, 8:13] = 1
    masks[2, 10:20, 0:8] = 1
    return SimpleNamespace(masks=_Masks(masks), names={0: "bolt", 1: "nut"},
                           boxes=SimpleNamespace(xyxy=_Tensor([[1, 1, 5, 5], [8, 8, 13, 13], [0, 10, 8, 20]]),
                                                 cls=_Tensor([0, 1, 0]), conf=_Tensor([0.75, 0.9, 0.75])))


@pytest.mark.parametrize("strategy,indices", [("all", [0, 1, 2]), ("center", [1]), ("largest", [2])])
def test_yolo_records_and_mask_describe_the_same_selected_instances(monkeypatch, strategy, indices):
    prediction = _prediction()
    monkeypatch.setattr(segmentation, "_predict_yolo_segmentation", lambda *args: [prediction])
    image = np.zeros((20, 20, 3), np.uint8)
    mask, payload = segmentation.run_yolo_segmentation(image, pick_strategy=strategy, device="cpu")
    assert "error" not in payload
    assert [row["id"] for row in payload["detections"]] == [f"yolo:{index}" for index in indices]
    assert payload["objects"] == len(indices)
    assert all(row["bbox_format"] == "xyxy" for row in payload["detections"])
    np.testing.assert_array_equal(mask, np.max(prediction.masks.data.data[indices], axis=0) * 255)
    for mode in ("single", "pipeline"):
        method = YoloSegCVMethod()
        result = (method.run(None, image, {"pick_strategy": strategy}) if mode == "single"
                  else method.run_as_step(image, {"pick_strategy": strategy}, {}))
        assert result.detections == payload["detections"]
        assert "detections" not in result.metrics
        assert result.normalized_status() == CVResultStatus.OK


@pytest.mark.parametrize("fault", ["no_boxes", "no_masks", "different_lengths", "nan", "negative_class"])
def test_malformed_model_output_is_failure_not_empty_success(monkeypatch, fault):
    prediction = _prediction()
    if fault == "no_boxes":
        prediction.boxes = None
    elif fault == "no_masks":
        prediction.masks = None
    elif fault == "different_lengths":
        prediction.boxes.conf = _Tensor([0.4])
    elif fault == "nan":
        prediction.boxes.xyxy.data[0, 0] = np.nan
    else:
        prediction.boxes.cls.data[0] = -1
    monkeypatch.setattr(segmentation, "_predict_yolo_segmentation", lambda *args: [prediction])
    result = YoloSegCVMethod().run_as_step(np.zeros((20, 20, 3), np.uint8), {}, {})
    assert result.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert result.detections is None
    assert result.issue_data()


def _records():
    return [
        {"id": "first", "bbox": [10, 0, 4, 4], "bbox_format": "xywh", "label": "bolt", "score": 0.8,
         "metadata": {"part": "A"}},
        {"id": "second", "bbox": [0, 0, 2, 2], "label": "bolt", "score": 0.8},
        {"id": "third", "bbox": [3, 3, 6, 6], "label": "nut", "score": 0.99},
    ]


def test_filter_predicates_sort_limit_and_record_metadata_are_lossless():
    records = _records()
    before = copy.deepcopy(records)
    selected = filter_detections(records, {"labels": "bolt", "min_score": 0.5, "min_area": 4,
                                            "max_area": 16, "sort_by": "score", "max_objects": 1})
    assert selected == [records[0]]  # Equal scores keep original order before top-k.
    assert selected[0] is not records[0]
    selected[0]["metadata"]["part"] = "changed"
    assert records == before
    assert [item["id"] for item in filter_detections(records, {"sort_by": "left_to_right"})] == ["second", "third", "first"]
    assert [item["id"] for item in filter_detections(records, {"sort_by": "area"})] == ["first", "third", "second"]


@pytest.mark.parametrize("payload,params", [
    ({"objects": 2}, {}), ([{"bbox": [0, 0, 2, 2]}], {"min_score": 0.5}),
    ([{"bbox": [0, 0, 2, 2]}], {"labels": "bolt"}),
    ([{"bbox": [2, 0, 1, 2]}], {}),
    ([{"bbox": [0, 0, 2, 2], "score": True}], {}),
    ([{"bbox": [0, 0, 2, 2], "score": 0.5, "confidence": 0.9}], {}),
    ([{"bbox": [0, 0, 2, 2], "metadata": float("nan")}], {}),
    ([], {"min_area": 20, "max_area": 5}), ([], {"sort_by": "bogus"}), ([], {"max_objects": True}),
])
def test_filter_rejects_missing_or_ambiguous_required_data(payload, params):
    with pytest.raises(ValueError):
        filter_detections(payload, params)


def _graph():
    package = build_method_flow_snippet_package("filter_yolo_objects")
    result = next(node for node in package.nodes if node.node_type == "result_output")
    return GraphSpec(nodes=package.nodes, edges=package.edges,
                     output_binding=GraphOutputBinding(result_node_id=result.id))


@pytest.mark.parametrize("invalid", [{"min_area": 30, "max_area": 10}, {"min_score": float("nan")}, {"max_objects": -1}])
def test_invalid_filter_draft_is_diagnosed_without_replacing_authored_values(invalid):
    graph = _graph()
    node = next(node for node in graph.nodes if node.node_type == "filter_detections")
    node.params.update(invalid)
    original = repr(node.params)
    plan = compile_graph_spec(graph)
    assert not plan.compatible
    assert repr(node.params) == original
    assert not next(item for item in plan.nodes if item.id == node.id).runtime_supported


def test_yolo_filter_to_real_python_and_result_table(monkeypatch):
    monkeypatch.setattr(segmentation, "_predict_yolo_segmentation", lambda *args: [_prediction()])
    graph = _graph()
    selected = next(node for node in graph.nodes if node.node_type == "filter_detections")
    selected.params.update({"labels": "bolt", "max_objects": 1})
    params = default_params("python_code")
    params.update({"trusted_code": True, "contract": {"version": 1,
        "inputs": [{"key": "detections", "kind": "detections"}],
        "outputs": [{"key": "values", "kind": "values"}]}})
    params = publish_source(params, 'def process(inputs):\n    return {"values": inputs["detections"]}\n')
    graph.nodes.append(build_graph_node("python_code", node_id="code", params=params))
    graph.edges.extend([new_graph_edge(selected.id, "detections", "code", "detections"),
                        new_graph_edge("code", "values", graph.output_binding.result_node_id, "values")])
    frame = CVFrame.from_roi_image(np.zeros((20, 20, 3), np.uint8),
                                  source_identity={"canonical_source_ref": "test://objects", "source_revision": 2})
    result, trace = run_method_flow_on_frame_traced(frame, graph,
        panel=SimpleNamespace(_allow_python_code_preview=True), python_executable=sys.executable)
    assert not result.issue_data()
    assert result.values.value == result.detections
    assert result.detections[0]["id"] == "yolo:0"
    entry = next(entry for entry in trace if entry["id"] == selected.id)
    table = next(item for item in entry["output_payloads"] if item["port_key"] == "detections")["table"]
    assert table["rows"][0]["id"] == "yolo:0"
    assert table["rows"][0]["class_id"] == "0"
    stored = build_returned_data_projection(result_payloads={"detections": result.detections, "values": result.values},
                                            metrics_payload={}, mask=None, contours=None)
    assert stored["detections"] == result.detections


def test_filter_preserves_empty_success_and_geometry_lineage(monkeypatch):
    monkeypatch.setattr(segmentation, "_predict_yolo_segmentation", lambda *args: [_prediction()])
    graph = _graph()
    source = next(node for node in graph.nodes if node.node_type == "source_image")
    yolo = next(node for node in graph.nodes if node.node_type == "yolo_seg")
    selected = next(node for node in graph.nodes if node.node_type == "filter_detections")
    graph.nodes.append(build_graph_node("preprocess_resize", node_id="resize", params={"mode": "scale", "scale": 0.5}))
    graph.edges = [edge for edge in graph.edges if edge.source_node_id != source.id]
    graph.edges.extend([new_graph_edge(source.id, "image", "resize", "image"), new_graph_edge("resize", "image", yolo.id, "image")])
    result, _ = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((40, 40, 3), np.uint8)), graph)
    assert not result.issue_data()
    assert result.detections[0]["bbox"] == [16.0, 16.0, 26.0, 26.0]
    assert result.detections[0]["id"] == "yolo:1"
    selected.params["labels"] = "absent"
    empty, _ = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((40, 40, 3), np.uint8)), graph)
    assert not empty.issue_data()
    assert empty.detections == []
    assert empty.normalized_status() == CVResultStatus.OK_EMPTY
    assert empty.mask is None and empty.contours is None


def test_filter_settings_are_typed_and_translatable(qtbot):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
    dialog = AdvancedMethodNodeSettingsDialog(build_graph_node("filter_detections"))
    qtbot.addWidget(dialog)
    assert dialog._generic_params_edit is None
    dialog._param_widgets["labels"].setText("bolt, nut")
    dialog._param_widgets["sort_by"].setCurrentIndex(2)
    before = dialog.get_result()[2]
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.get_result()[2] == before
    assert before["labels"] == "bolt, nut" and before["sort_by"] == "area"


@pytest.mark.parametrize("invalid", [
    {"max_objects": -2}, {"min_score": float("nan")},
    {"min_area": 10, "max_area": 5}, {"unknown": 3},
])
def test_opening_invalid_filter_settings_preserves_draft_until_explicit_reset(qtbot, invalid):
    from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
    node = build_graph_node("filter_detections")
    node.params.update(invalid)
    original = repr(node.params)
    dialog = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(dialog)
    assert dialog._generic_params_edit is not None
    with pytest.raises(ValueError):
        dialog.get_result()
    assert repr(node.params) == original
    dialog._reset_to_defaults()
    assert dialog.get_result()[2] == FILTER_DEFAULTS
    assert repr(node.params) == original
