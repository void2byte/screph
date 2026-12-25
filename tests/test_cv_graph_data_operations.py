"""Explicit raster/scalar operations, source integrity and authoring UX."""
from ui_common.combobox import combo_item_enabled
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QApplication

from vision.cv_algorithms.raster_composition import blend_images, combine_masks
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.programmable.values import CVValuePayload
from screen_selector.cv.programmable.value_paths import scalar_at_path, scalar_field_suggestions
from screen_selector.cv.programmable.contracts import default_params, publish_source
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node, get_graph_node_authoring_catalog
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge, serialize_graph_spec, deserialize_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.snippets import build_method_flow_snippet_package
from screen_selector.cv.pipeline.method_graph_ui.data_operation_contracts import evaluate_data_operation
from screen_selector.cv.pipeline.method_graph_ui.data_operation_widgets import value_fields_for_node
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog
from screen_selector.cv.pipeline.method_graph_ui.node_item import _NodeItem
from screen_selector.cv.pipeline.method_graph_ui.node_presentation import _node_subtitle_text
from screen_selector.cv.pipeline.method_graph_ui.control_presentation import control_title


@pytest.mark.parametrize("operation,expected", [
    ("union", [0, 255, 255, 255]), ("intersection", [0, 0, 0, 255]),
    ("subtract", [0, 255, 0, 0]), ("xor", [0, 255, 255, 0]),
])
def test_mask_set_operations_have_explicit_order_and_binary_output(operation, expected):
    a = np.array([[0, .1, -2, 1]], np.float32)
    b = np.array([[0, 0, 7, 255]], np.uint8)
    saved_a, saved_b = a.copy(), b.copy()
    result = combine_masks(a, b, operation)
    assert result.dtype == np.uint8 and result.tolist() == [expected]
    assert np.array_equal(a, saved_a) and np.array_equal(b, saved_b)
    assert not combine_masks(np.zeros((2, 2)), np.zeros((2, 2)), operation).any()


@pytest.mark.parametrize("bad", [None, np.array([]), np.zeros((2, 2, 1)), np.full((2, 2), np.nan), np.array([[object()]])])
def test_mask_operation_rejects_missing_or_invalid_pixels(bad):
    with pytest.raises(ValueError):
        combine_masks(np.zeros((2, 2)), bad)


@pytest.mark.parametrize("percent,expected", [(0, 20), (25, 60), (50, 100), (100, 180)])
def test_image_blend_percent_and_ownership(percent, expected):
    a, b = np.full((3, 4, 3), 20, np.uint8), np.full((3, 4, 3), 180, np.uint8)
    result = blend_images(a, b, percent)
    assert np.all(result == expected) and result.dtype == a.dtype
    result[:] = 0
    assert np.all(a == 20) and np.all(b == 180)


@pytest.mark.parametrize("bad,percent", [(None, 0), (np.zeros((2, 2)), 50),
    (np.zeros((2, 2, 3), np.uint16), 50), (np.zeros((2, 2, 3), np.uint8), float("nan")),
    (np.zeros((2, 2, 3), np.uint8), True), (np.zeros((2, 2, 3), np.uint8), 101)])
def test_blend_requires_both_valid_matching_images_even_at_endpoints(bad, percent):
    with pytest.raises(ValueError):
        blend_images(np.zeros((2, 2, 3), np.uint8), bad, percent)


@pytest.mark.parametrize("value,kind", [(0, "number"), (False, "boolean"), (None, "null"), ("", "text")])
def test_scalar_extraction_preserves_presence_and_type(value, kind):
    result = evaluate_data_operation("extract_value", {"path": "/a~1b/0/~0", "value_type": kind},
                                     {"values": CVValuePayload({"a/b": [{"~": value}]})})
    assert result["values"].value == value and type(result["values"].value) is type(value)


@pytest.mark.parametrize("path,kind", [("/missing", "any"), ("/items", "any"), ("/items/00", "any"),
    ("/items/2", "any"), ("items", "any"), ("/flag", "number"), ("/array", "any")])
def test_scalar_extraction_does_not_guess_reduce_or_coerce(path, kind):
    payload = CVValuePayload({"items": [2], "flag": False, "array": np.arange(3)})
    with pytest.raises(ValueError):
        evaluate_data_operation("extract_value", {"path": path, "value_type": kind}, {"values": payload})


def test_field_suggestions_are_bounded_escaped_and_resolvable():
    payload = CVValuePayload({"a/b": {"~flag": False}, "none": None, "array": np.zeros(5000), "rows": list(range(2000))})
    fields = scalar_field_suggestions(payload)
    assert len(fields) == 100
    assert fields[0] == {"path": "/a~1b/~0flag", "kind": "boolean", "preview": "false"}
    assert all(len(field["preview"]) <= 81 for field in fields)
    assert all(scalar_at_path(payload, field["path"]) is not payload.value for field in fields)
    assert all(field["path"] != "/array" for field in fields)


def _snippet(name):
    package = build_method_flow_snippet_package(name)
    sink = next(node for node in package.nodes if node.node_type == "result_output")
    return GraphSpec(nodes=package.nodes, edges=package.edges, output_binding=GraphOutputBinding(result_node_id=sink.id))


def _frame():
    image = np.zeros((64, 64, 3), np.uint8)
    image[12:40, 15:48] = 180
    return CVFrame.from_roi_image(image, source_identity={"canonical_source_ref": "test://data-operations", "source_revision": 1})


@pytest.mark.parametrize("snippet,operation,kind", [("mask_intersection", "mask_combine", "mask"),
                                                    ("image_blend_compare", "image_blend", "image")])
def test_ready_fragments_execute_real_cv_and_keep_parameters_on_roundtrip(snippet, operation, kind):
    graph = _snippet(snippet)
    plan = compile_graph_spec(graph)
    assert plan.compatible and not plan.linear_pipeline_exportable
    restored = deserialize_graph_spec(serialize_graph_spec(graph))
    result, trace = run_method_flow_on_frame_traced(_frame(), restored)
    assert not result.issue_data()
    assert getattr(result, kind) is not None
    entry = next(entry for entry in trace if entry["type"] == operation)
    assert entry["runtime_state"] == "executed"
    assert len(entry["input_payloads"]) == 2
    assert next(item for item in entry["output_payloads"] if item["port_key"] == kind)["preview_qimg"] is not None


def test_composition_rejects_different_coordinate_frames():
    graph = _snippet("image_blend_compare")
    source = next(node for node in graph.nodes if node.node_type == "source_image")
    blend = next(node for node in graph.nodes if node.node_type == "image_blend")
    graph.nodes.append(build_graph_node("preprocess_resize", node_id="resize", params={"mode": "scale", "scale": .5}))
    graph.edges = [edge for edge in graph.edges if not (edge.target_node_id == blend.id and edge.target_port_key == "image_b")]
    graph.edges.extend([new_graph_edge(source.id, "image", "resize", "image"), new_graph_edge("resize", "image", blend.id, "image_b")])
    result, trace = run_method_flow_on_frame_traced(_frame(), graph)
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert any(issue["code"] == "method_flow_data_operation_incoherent" for issue in result.issue_data())
    assert next(entry for entry in trace if entry["id"] == blend.id)["runtime_state"] == "error"


def test_both_composition_inputs_are_required_by_compiler():
    graph = _snippet("mask_intersection")
    combine = next(node for node in graph.nodes if node.node_type == "mask_combine")
    graph.edges = [edge for edge in graph.edges if not (edge.target_node_id == combine.id and edge.target_port_key == "mask_b")]
    assert not compile_graph_spec(graph).compatible


def test_real_python_scalar_flows_through_extraction_into_condition_and_inspection():
    params = default_params("python_code")
    params.update({"trusted_code": True, "contract": {"version": 1, "inputs": [{"key": "image", "kind": "image"}],
                   "outputs": [{"key": "values", "kind": "values"}]}})
    params = publish_source(params, 'def process(inputs):\n    return {"values": {"score": 0.9, "passed": False}}\n')
    graph = GraphSpec(nodes=[build_graph_node(kind, node_id=identity, params=values) for kind, identity, values in (
        ("source_image", "source", {}), ("python_code", "code", params),
        ("extract_value", "scalar", {"path": "/score", "value_type": "number"}),
        ("condition_value", "condition", {"expected": .8}), ("result_output", "result", {}))],
        edges=[new_graph_edge(*edge) for edge in (("source", "image", "code", "image"),
               ("code", "values", "scalar", "values"), ("scalar", "values", "condition", "values"),
               ("condition", "values", "result", "values"))], output_binding=GraphOutputBinding(result_node_id="result"))
    frame, trace = run_method_flow_on_frame_traced(_frame(), graph,
        panel=SimpleNamespace(_allow_python_code_preview=True), python_executable=sys.executable)
    assert not frame.issue_data() and frame.values.value == .9 and frame.preview_qimg is None
    assert next(entry for entry in trace if entry["id"] == "condition")["debug"]["condition"] is True
    fields = value_fields_for_node(graph, "scalar", SimpleNamespace(trace=trace))
    assert [field["path"] for field in fields] == ["/score", "/passed"]
    assert value_fields_for_node(graph, "source", SimpleNamespace(trace=trace)) == []
    assert value_fields_for_node(graph, "scalar", None) == []


@pytest.mark.parametrize("kind,bad", [("mask_combine", {"operation": "unknown"}),
    ("mask_combine", {"operation": ["union"]}),
    ("image_blend", {"percent_b": float("nan")}), ("extract_value", {"path": "not-a-path"})])
def test_invalid_imports_stay_invalid_until_explicit_reset(qtbot, kind, bad):
    node = build_graph_node(kind, params=bad)
    before = repr(node.params)
    assert isinstance(_node_subtitle_text(node), str)
    dialog = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(dialog)
    with pytest.raises(ValueError):
        dialog.get_result()
    assert repr(node.params) == before and not dialog._control_widget.error_label.isHidden()
    dialog._reset_to_defaults()
    dialog.get_result()
    assert repr(node.params) == before


def test_operation_forms_field_selection_slider_and_retranslation(qtbot):
    fields = scalar_field_suggestions(CVValuePayload({"a/b": False, "score": .8, "label": "<b>text</b>"}))
    dialog = AdvancedMethodNodeSettingsDialog(build_graph_node("extract_value"), value_fields=fields)
    qtbot.addWidget(dialog)
    dialog.show()
    control = dialog._control_widget
    combo = control._field_choices
    tooltip = combo.itemData(combo.findData("/label"), Qt.ItemDataRole.ToolTipRole)
    assert "&lt;b&gt;" in tooltip and "<b>" not in tooltip
    index = combo.findData("/a~1b")
    combo.setCurrentIndex(index)
    with qtbot.waitSignal(dialog.settings_changed):
        combo.activated.emit(index)
    assert dialog.get_result()[2]["path"] == "/a~1b"
    changes = []
    dialog.settings_changed.connect(lambda: changes.append(True))
    before = dialog.get_result()[2]
    QApplication.sendEvent(control, QEvent(QEvent.Type.LanguageChange))
    assert dialog.get_result()[2] == before and not changes
    assert dialog._generic_params_edit is None and dialog._auto_tune_controls.isHidden()
    blend = AdvancedMethodNodeSettingsDialog(build_graph_node("image_blend"))
    qtbot.addWidget(blend)
    blend._control_widget._blend_slider.setValue(2500)
    assert blend.get_result()[2] == {"percent_b": 25.0}
    blend._control_widget.widgets["percent_b"].setValue(37.123456)
    assert blend.get_result()[2]["percent_b"] == 37.123456
    blend._reset_to_defaults()
    assert blend._control_widget._blend_slider.value() == 5000


def test_non_numeric_comparisons_offer_only_equality(qtbot):
    dialog = AdvancedMethodNodeSettingsDialog(build_graph_node("condition_value"))
    qtbot.addWidget(dialog)
    widgets = dialog._control_widget.widgets
    widgets["expected_type"].setCurrentIndex(widgets["expected_type"].findData("false"))
    assert dialog.get_result()[2] == {"path": "", "operator": "eq", "expected": False}
    assert not combo_item_enabled(widgets["operator"], widgets["operator"].findData("ge"))


@pytest.mark.parametrize("query,kind", [("вычесть out:mask", "mask_combine"),
    ("смешать out:image", "image_blend"), ("извлечь out:values", "extract_value")])
def test_operations_can_be_found_by_task_and_port(qtbot, query, kind):
    dialog = QuickAddNodeDialog(list(get_graph_node_authoring_catalog().items()))
    qtbot.addWidget(dialog)
    dialog.search_edit.setText(query)
    assert kind in {dialog.list_widget.item(index).data(Qt.ItemDataRole.UserRole) for index in range(dialog.list_widget.count())}


@pytest.mark.parametrize("kind", ["mask_combine", "image_blend", "extract_value", "source_image", "result_output"])
def test_default_card_title_remains_readable_after_execution(qtbot, kind):
    node = build_graph_node(kind)
    item = _NodeItem(node, lambda *_: None, SimpleNamespace(_show_runtime_badges=True))
    before = item.width
    item.set_runtime_entry({"runtime_badge": "COMBINE"})
    assert item.width == before
    font = QFont(QApplication.font())
    font.setBold(True)
    assert item._header_chrome_rects()["title"].width() >= QFontMetricsF(font).horizontalAdvance(control_title(kind, node.title))
