from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.method_graph_ui.host_widget import (
    AdvancedCVMethodFlowHost,
)
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.workspace import (
    CVMethodFlowWorkspace,
)


class _GraphResultPanel(QWidget):
    result_ready = Signal(object)

    def __init__(self):
        super().__init__()
        self._pipeline_frame = None
        self._pipeline_step_previews = []


def _image(color) -> QImage:
    image = QImage(24, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def _advanced_frame() -> CVFrame:
    return CVFrame(metrics={"runtime": "advanced_method_flow"})


def _trace(*stages: tuple[str, object]) -> list[dict]:
    return [
        {
            "id": stage_id,
            "idx": index,
            "type": "preprocess_grayscale",
            "title": stage_id,
            "runtime_state": "executed",
            "qimg": image,
        }
        for index, (stage_id, image) in enumerate(stages, start=1)
    ]


def _publish(panel: _GraphResultPanel, trace: list[dict]) -> None:
    panel._pipeline_frame = _advanced_frame()
    panel._pipeline_step_previews = trace
    panel.result_ready.emit({"kind": "cv_result"})


def test_hidden_graph_paints_the_latest_condition_when_shown(qapp):
    panel = _GraphResultPanel()
    host = AdvancedCVMethodFlowHost(panel)
    try:
        node_id = host.get_graph_spec().nodes[0].id
        host.show()
        _publish(panel, [{"id": node_id, "runtime_badge": "TRUE"}])
        host._flush_runtime_ui_refresh()
        item = host.graph_view._node_items[node_id]
        assert item._runtime_entry["runtime_badge"] == "TRUE"
        host.hide()
        _publish(panel, [{"id": node_id, "runtime_badge": "FALSE"}])
        host.show()
        assert item._runtime_entry["runtime_badge"] == "FALSE"
        assert not host._runtime_refresh_pending
    finally:
        host.close()
        panel.close()


def test_graph_result_inspector_syncs_frozen_trace_without_draft_mutation(qtbot):
    panel = _GraphResultPanel()
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(panel)
    qtbot.addWidget(host)
    host.show()

    try:
        node_ids = [node.id for node in host.get_graph_spec().nodes[:2]]
        first_image, second_image = _image("red"), _image("blue")
        _publish(panel, _trace((node_ids[0], first_image), (node_ids[1], second_image)))
        qtbot.waitUntil(lambda: len(host.result_previews.stages) == 2)
        assert host.graph_view.get_selected_node_id() == ""

        host.resize(900, 650)
        host.reveal_results_dock()
        qtbot.waitUntil(lambda: host.preview_dock.isVisible())
        assert host.result_previews.selected_stage_id == node_ids[0]
        assert host.result_previews.image_view.image is not None
        assert host.graph_view.get_selected_node_id() == ""
        assert host.graph_view.width() >= 500
        assert host.preview_dock.width() >= host.preview_dock.minimumWidth()

        before_spec = serialize_graph_spec(host.get_graph_spec())
        changed = []
        host.changed.connect(lambda: changed.append(True))

        host.graph_view.select_node(node_ids[0])
        qtbot.waitUntil(lambda: host.result_previews.selected_stage_id == node_ids[0])
        displayed = host.result_previews.image_view.image
        assert displayed is not None
        assert displayed.pixelColor(0, 0) == first_image.pixelColor(0, 0)

        host.result_previews.stage_box.setCurrentIndex(1)
        qtbot.waitUntil(lambda: host.graph_view.get_selected_node_id() == node_ids[1])
        assert host.result_previews.selected_stage_id == node_ids[1]
        assert serialize_graph_spec(host.get_graph_spec()) == before_spec
        assert changed == []

        host.mutate_graph_spec(
            lambda graph: setattr(graph.nodes[0], "enabled", False),
            mutation_operation="test.result_inspector_stale_draft",
        )
        assert "предыдущий запуск" in host.result_previews.run_label.text()
        host._schedule_runtime_ui_refresh(immediate=True)
        assert "предыдущий запуск" in host.result_previews.run_label.text()

        fresh_image = _image("green")
        _publish(panel, _trace((node_ids[1], fresh_image)))
        qtbot.waitUntil(lambda: len(host.result_previews.stages) == 1)
        assert host.result_previews.selected_stage_id == ""
        assert host.result_previews.image_view.image is None

        host.graph_view.select_node(node_ids[1])
        qtbot.waitUntil(lambda: host.result_previews.selected_stage_id == node_ids[1])
        displayed = host.result_previews.image_view.image
        assert displayed is not None
        assert displayed.pixelColor(0, 0) == fresh_image.pixelColor(0, 0)
        assert "предыдущий запуск" not in host.result_previews.run_label.text()
    finally:
        host.close()
        panel.close()


def test_graph_result_inspector_clears_for_missing_or_non_graph_runtime(qtbot):
    panel = _GraphResultPanel()
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(panel)
    qtbot.addWidget(host)
    host.show()

    try:
        stage_id = host.get_graph_spec().nodes[0].id
        _publish(panel, _trace((stage_id, _image("red"))))
        qtbot.waitUntil(lambda: len(host.result_previews.stages) == 1)

        _publish(panel, [])
        qtbot.waitUntil(lambda: not host.result_previews.stages)
        assert host.result_previews.image_view.image is None
        assert host.result_previews.selected_stage_id == ""

        panel._pipeline_frame = CVFrame(metrics={"runtime": "linear_pipeline"})
        panel._pipeline_step_previews = _trace((stage_id, _image("blue")))
        panel.result_ready.emit({"kind": "cv_result"})
        qtbot.waitUntil(lambda: not host.result_previews.stages)
        assert host.result_previews.image_view.image is None
    finally:
        host.close()
        panel.close()


def test_graph_stage_action_opens_expanded_editor(monkeypatch):
    from screen_selector.cv.pipeline import stage_gallery

    calls = []
    panel = object()
    workspace = SimpleNamespace(_panel=panel)
    monkeypatch.setattr(stage_gallery, "show_stage_gallery", lambda **kwargs: calls.append(kwargs))

    CVMethodFlowWorkspace._expand_graph(workspace)

    assert calls == [dict(panel=panel, parent=workspace, source="graph")]
