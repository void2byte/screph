"""Actual frame-trial graph images belong to native nodes, not ordinary CV."""
from types import SimpleNamespace
import json

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QObject, QPoint, Signal, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QMenu, QPushButton, QVBoxLayout, QWidget
from ui_common.demo_timing import DemoTiming

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.frame_trials.store import FrameTrialStore
from screen_selector.cv.frame_trials.execution import run_frames
from screen_selector.capture.application.temporal_reader import CapturedFrameTemporalReader
from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec, serialize_graph_spec
from screen_selector.cv.pipeline.runtime_preview import runtime_preview_image
from screen_selector.cv.pipeline.stage_gallery import show_stage_gallery

from test_cv_frame_trials import _request, _source, _token


@pytest.mark.parametrize("demonstration", [False, True])
def test_native_settings_menu_holds_reading_and_selected_action_only_for_demo(qtbot, demonstration):
    from application_test_lab.journeys.cv_frame_trials import _menu_click
    parent = QWidget()
    qtbot.addWidget(parent)
    button = QPushButton("Settings", parent)
    parent.resize(400, 300)
    menu = QMenu(button)
    menu.setObjectName("trial-settings")
    submenu = menu.addMenu("Scope")
    submenu.setObjectName("trial-scope")
    action = submenu.addAction("All frames")
    action.setObjectName("cvTrialAutoScope_all")
    button.clicked.connect(lambda: menu.exec(button.mapToGlobal(QPoint(0, button.height()))))
    ex = QObject(parent)
    ex.cancel_requested = False
    ex.final_evidence = {}
    ex.panel = SimpleNamespace(frame_trial_controls=SimpleNamespace(settings=button))
    ex.actions = SimpleNamespace(reveal=lambda _widget: None)
    if demonstration:
        ex.menu_timing = DemoTiming().with_overrides(reason="Exercise the native demo timer", region_dwell=.12, before_click=.1)
    parent.show()
    # The journey yields presentation steps only with a presentation owner.
    assert list(_menu_click(ex, action.objectName(), gear=True)) == []
    evidence = ex.final_evidence["native_menu_actions"][0]
    assert evidence["triggered"] and not menu.isVisible()
    assert len(evidence["holds"]) == 2
    for row in evidence["holds"]:
        if demonstration:
            assert row["visible_s"] >= .22 and row["selected_s"] >= .1
        else:
            assert evidence["reading_hold_s"] == evidence["selection_hold_s"] == 0


class TrialGraphPanel(QWidget):
    result_ready = Signal(object)


def test_real_trial_trace_projects_into_expanded_native_graph_without_ordinary_result(tmp_path, qtbot):
    images, snapshot = _source()
    request = _request("graph")
    store = FrameTrialStore(tmp_path)
    run = store.create_run({"indices": [0, 1, 2]})
    run_frames(request, snapshot, CapturedFrameTemporalReader(lambda index, _space: images[index]),
               store, run, _token(), lambda *_args: None)
    panel = TrialGraphPanel()
    qtbot.addWidget(panel)
    unrelated = QImage(24, 16, QImage.Format.Format_RGB32)
    unrelated.fill(QColor("red"))
    panel._pipeline_frame = CVFrame(metrics={"runtime": "linear_pipeline"})
    panel._pipeline_step_previews = [{"id": "ordinary", "type": "canny", "qimg": unrelated}]
    ordinary_frame, ordinary_trace = panel._pipeline_frame, panel._pipeline_step_previews
    panel.frame_trials = SimpleNamespace(viewing=True, panel=panel, run_id=run, frame_index=0,
                                          selected_result=store.read_result(run, 0))
    layout = QVBoxLayout(panel)
    host = AdvancedCVMethodFlowHost(panel)
    layout.addWidget(host)
    host.import_graph_spec(deserialize_graph_spec(json.loads(request.method_flow_json)))
    panel.pipeline_editor = SimpleNamespace(graph_host=host)
    panel.resize(1200, 800)
    panel.show()
    graph = host.graph_view
    before = serialize_graph_spec(host.get_graph_spec())
    window = None
    try:
        host._schedule_runtime_ui_refresh(immediate=True)
        window = show_stage_gallery(panel=panel, parent=panel, source="graph")
        qtbot.addWidget(window)
        window.showMaximized()
        qtbot.waitUntil(lambda: window.isMaximized() and host.isVisible())
        qtbot.mouseClick(host.zoom_fit_btn, Qt.MouseButton.LeftButton)
        assert window._attached_editor is host
        assert graph._show_node_previews
        for index in (0, 1):
            panel.frame_trials.frame_index = index
            panel.frame_trials.selected_result = store.read_result(run, index)
            host._schedule_runtime_ui_refresh(immediate=True)
            node = graph._node_items["edge"]
            preview = runtime_preview_image(node._runtime_entry)
            assert node._has_runtime_preview() and preview is not None
            image = preview.convertToFormat(QImage.Format.Format_Grayscale8)
            actual = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()]
            expected = cv2.Canny(cv2.cvtColor(cv2.GaussianBlur(images[index], (3, 3), 0), cv2.COLOR_BGR2GRAY), 45, 135)
            np.testing.assert_array_equal(actual, expected)
            assert "ordinary" not in graph._runtime_trace_map
        assert panel._pipeline_frame is ordinary_frame
        assert panel._pipeline_step_previews is ordinary_trace
        assert serialize_graph_spec(host.get_graph_spec()) == before
        qtbot.mouseClick(window.close_button, Qt.MouseButton.LeftButton)
        assert host.parentWidget() is panel and layout.indexOf(host) == 0
        assert not graph._show_node_previews
        qtbot.waitUntil(host.isVisible)
        panel.frame_trials.viewing = False
        host._schedule_runtime_ui_refresh(immediate=True)
        assert not graph._runtime_trace_map
    finally:
        if window is not None:
            window.close()
        panel.close()
        store.close()
