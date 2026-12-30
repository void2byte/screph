"""Selected ancestry, immutable recipe admission, and transient result UX."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QPushButton, QWidget

from screen_selector.cv.async_ops.integration import init_async_processing
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot, LocalCVPanelSettingsPort
from screen_selector.cv.panel.execution_context import CVExecutionContextToken, CVPanelExecutionContext
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge, serialize_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.target_execution import build_target_graph
from screen_selector.cv.pipeline.method_graph_ui.target_inspection_dialog import GraphTargetInspectionDialog
from screen_selector.cv.methods.core.types import CVFrame


def _graph():
    return GraphSpec(nodes=[build_graph_node(kind, node_id=key) for key, kind in (
        ("source", "source_image"), ("nested", "graph_subgraph"), ("later", "preprocess_gamma"), ("result", "result_output"))],
        edges=[new_graph_edge(*edge) for edge in (("source", "image", "nested", "image"),
            ("nested", "image", "later", "image"), ("later", "image", "result", "image"))],
        output_binding=GraphOutputBinding(result_node_id="result"))


def test_target_projection_ignores_downstream_error_but_validates_own_ancestry():
    graph = _graph()
    graph.nodes[2].params["gamma"] = -5
    before = deepcopy(serialize_graph_spec(graph))
    target, plan = build_target_graph(graph, "nested", "image")
    assert plan.compatible and {n.id for n in target.nodes} == {"source", "nested", "inspection-result"}
    result, trace = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.full((12, 13, 3), 60, np.uint8)), target, compiled_plan=plan)
    assert not result.issue_data() and {row["id"] for row in trace} == {"source", "nested", "inspection-result"}
    assert next(row for row in trace if row["id"] == "nested")["nested_runs"]
    assert serialize_graph_spec(graph) == before
    graph.edges = []
    with pytest.raises(ValueError):
        build_target_graph(graph, "nested", "image")


@pytest.mark.parametrize("node,port", [("missing", "image"), ("source", "image"), ("nested", "invalid")])
def test_invalid_target_is_not_silently_replaced_by_final_result(node, port):
    with pytest.raises(ValueError):
        build_target_graph(_graph(), node, port)


class _Panel(QWidget):
    def __init__(self, graph):
        super().__init__()
        self.apply_btn = QPushButton(self)
        self.apply_to_full_image_chk = QCheckBox(self)
        self.apply_to_full_image_chk.setChecked(True)
        self.execution_context = replace(CVPanelExecutionContext.main_roi(owner_id="target-test",
            context_token=CVExecutionContextToken(owner_id="target-test", source_revision=1, context_revision=2, request_revision=0)),
            method_catalog_mode="general")
        self.revision = "source:1:context:2"
        self.pipeline_editor = SimpleNamespace(get_runtime_graph_spec=lambda: graph)
        self._auto_save_on_apply = True
        self._pipeline_frame = object()
        self._pipeline_step_previews = [{"old": True}]
        self.source = CVPanelInputSnapshot(np.full((15, 17, 3), 80, np.uint8), (0., 0., 17., 15.), "test://target", 1, 2)
        init_async_processing(self)
        self.context_ports = SimpleNamespace(settings=LocalCVPanelSettingsPort(), recipe=DefaultCVPanelRecipePort(),
            input=SimpleNamespace(capture_full_image=lambda panel: self.source), jobs=self._cv_apply_jobs)

    def current_selection_context_token(self):
        return SimpleNamespace(stable_key=self.revision)


@pytest.mark.parametrize("operation", ["graph_subgraph", "canny"])
def test_selected_run_uses_real_panel_job_owner_and_does_not_publish_main_result(qtbot, operation):
    graph = _graph()
    if operation == "canny":
        graph.nodes[1] = build_graph_node("canny", node_id="nested")
    panel = _Panel(graph)
    qtbot.addWidget(panel)
    original_frame, original_trace = panel._pipeline_frame, panel._pipeline_step_previews
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(host)
    host.set_graph_spec(graph)
    before = deepcopy(serialize_graph_spec(host.get_graph_spec()))
    dialog = GraphTargetInspectionDialog(host, graph.nodes[1])
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.run_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not dialog._running, timeout=10000)
    assert dialog._snapshot is not None, dialog.status.text()
    assert not dialog._snapshot._pipeline_frame.issue_data()
    assert dialog.previews.image_view.isVisible()
    assert not dialog.previews.image_view.viewport().visibleRegion().isEmpty()
    if operation == "canny":
        assert dialog.previews.image_view.image.pixelColor(0, 0).red() == 0
        assert dialog._completed_port == "mask"
    displayed = dialog.previews.image_view.image
    dialog.previews.retranslate_ui()
    dialog.browser.retranslate_ui()
    assert dialog.previews.image_view.image == displayed
    assert {row["id"] for row in dialog._snapshot._pipeline_step_previews} == {"source", "nested", "inspection-result"}
    assert panel._pipeline_frame is original_frame and panel._pipeline_step_previews is original_trace
    assert serialize_graph_spec(host.get_graph_spec()) == before
    assert not panel.context_ports.jobs.is_running
    [entry] = panel.context_ports.jobs.runs._entries.values()
    assert (entry.row["kind"], entry.row["initiator"], entry.row["started"], entry.row["published"]) == (
        "graph_inspection", "user", True, False)
    # A plain picture has no edges, so Canny is the step that found nothing.
    assert entry.row["outcome"] == ("empty" if operation == "canny" else "success")
    assert (entry.row["problem_step"] or {}).get("id") == ("nested" if operation == "canny" else None)
    panel.revision = "source:2:context:3"
    qtbot.waitUntil(lambda: dialog.previews._stale and dialog.browser._stale, timeout=2000)
    assert not panel.context_ports.jobs.is_running
    host.changed.emit()
    assert dialog.previews._stale and dialog.browser._stale
    dialog.reject()


@pytest.mark.parametrize("action", ["change_input", "close"])
def test_target_result_is_discarded_after_input_change_or_dialog_close(qtbot, monkeypatch, action):
    import threading
    from screen_selector.cv.pipeline.method_graph_ui import target_inspection_dialog as module
    original = module.execute_cv_apply_request
    started, release = threading.Event(), threading.Event()
    def delayed(job_request, token, request):
        started.set()
        while not release.wait(.01):
            token.checkpoint()
        return original(job_request, token, request)
    monkeypatch.setattr(module, "execute_cv_apply_request", delayed)
    graph = _graph()
    panel = _Panel(graph)
    qtbot.addWidget(panel)
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(host)
    host.set_graph_spec(graph)
    dialog = GraphTargetInspectionDialog(host, graph.nodes[1])
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.run_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(started.is_set, timeout=10000)
    if action == "change_input":
        panel.revision = "different-source"
    else:
        dialog.reject()
    release.set()
    qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=10000)
    assert dialog._snapshot is None
    assert panel._pipeline_step_previews == [{"old": True}]


def test_named_non_image_nested_input_uses_its_actual_port_contract(qapp):
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import publish_definition
    body = GraphSpec(nodes=[build_graph_node("graph_input", node_id="segment", params={"name": "segment", "kind": "mask"}),
        build_graph_node("condition_mask", node_id="coverage"), build_graph_node("result_output", node_id="result")],
        edges=[new_graph_edge("segment", "value", "coverage", "mask"), new_graph_edge("coverage", "values", "result", "values")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    definition = publish_definition(body,
        inputs=[{"key": "segment", "label": "My mask", "kind": "mask", "node_id": "segment"}],
        outputs=[{"key": "score", "label": "Measured coverage", "kind": "values", "port": "values", "node_id": "coverage"}])
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"), build_graph_node("canny", node_id="edges"),
        build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition}), build_graph_node("result_output", node_id="result")],
        edges=[new_graph_edge(*edge) for edge in (("source", "image", "edges", "image"), ("edges", "mask", "nested", "segment"),
            ("nested", "score", "result", "values"))], output_binding=GraphOutputBinding(result_node_id="result"))
    frame, trace = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((12, 13, 3), np.uint8)), graph)
    assert not frame.issue_data(), frame.issue_data()
    assert frame.values.value == 0
    nested = next(entry for entry in trace if entry["id"] == "nested")
    assert nested["output_payloads"][0]["port_key"] == "score"


def test_nested_methods_cannot_bypass_presentation_policy_or_mode(qapp):
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import default_definition, publish_definition
    from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_presentation_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
    definition = default_definition()
    body = deserialize_graph_spec(definition["graph"])
    operation_index = next(index for index, node in enumerate(body.nodes) if node.id == "gamma")
    body.nodes[operation_index] = build_graph_node("template_match", node_id="gamma")
    body.edges.append(new_graph_edge("source", "image", "gamma", "template"))
    definition = publish_definition(body, inputs=definition["inputs"], outputs=definition["outputs"])
    graph = _graph()
    graph.nodes[1] = build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition})
    assert not analyze_presentation_graph_spec(graph).allowed
    graph.nodes[1] = build_graph_node("graph_subgraph", node_id="nested")
    graph.cv_mode = "industrial"
    assert not compile_graph_spec(graph).compatible


def test_built_in_port_names_are_translated_and_authored_ones_are_kept(qtbot, qapp):
    from pathlib import Path

    from PySide6.QtCore import QTranslator

    from screen_selector.cv.pipeline.method_graph_ui.models import GraphPortSpec

    nested = build_graph_node("graph_subgraph", node_id="nested")
    nested.outputs = (*nested.outputs, GraphPortSpec("mask", "mask", "Маска"), GraphPortSpec("other", "image", "Мой выход"))
    graph = _graph()
    panel = _Panel(graph)
    qtbot.addWidget(panel)
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(host)

    def names(node):
        dialog = GraphTargetInspectionDialog(host, node)
        qtbot.addWidget(dialog)
        return [dialog.ports.itemText(index) for index in range(dialog.ports.count())]

    translator = QTranslator()
    assert translator.load(str(Path(__file__).parents[1] / "i18n" / "en_US_auto.qm"))
    qapp.installTranslator(translator)
    try:
        assert names(nested) == ["Image · image", "Маска · mask", "Мой выход · image"]
        assert names(build_graph_node("roi_map", node_id="roi")) == ["Data · values"]
        roi_masks = build_graph_node("place_roi_masks", node_id="masks")
        assert names(roi_masks) == ["Mask · mask", "Data · values"]
    finally:
        qapp.removeTranslator(translator)
