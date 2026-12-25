from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.pipeline.method_graph_ui.payload_browser import StructuredPayloadBrowser
from screen_selector.cv.pipeline.method_graph_ui import payload_inspector


def _payload():
    image = QImage(100, 50, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    metadata = {"coordinate_space": "input_image_px", "source_identity": {"source_ref": "same", "revision": "frozen"},
                "spatial": {"spatial_generation": 1}}
    return {"kind": "detections", "port_key": "detections",
            "inspection_preview": {**metadata, "qimg": image, "image_size": [100, 50]},
            "table": {"title": "Detections", "columns": ["id", "label", "bbox"],
                      "rows": [{"id": "a", "label": "first", "bbox": "[5,5,15,15]"},
                               {"id": "b", "label": "second", "bbox": "[50,5,80,30]"}],
                      "row_geometry": [{**metadata, "bbox_format": "xyxy", "bbox": [5, 5, 15, 15]},
                                       {**metadata, "bbox_format": "xyxy", "bbox": [50, 5, 80, 30]}]}}


def _click_row(qtbot, browser, row):
    qtbot.mouseClick(browser.table.viewport(), Qt.MouseButton.LeftButton,
                     pos=browser.table.visualItemRect(browser.table.item(row, 0)).center())


def test_filtered_row_projects_original_geometry_and_clears_overlay_on_new_filter(qtbot):
    browser = StructuredPayloadBrowser()
    qtbot.addWidget(browser)
    browser.resize(750, 450)
    browser.show()
    payload = _payload()
    table = payload_inspector._extract_table_from_payload(payload, default_key="detections")
    emitted = []
    browser.previewChanged.connect(emitted.append)
    browser.set_tables([table])
    browser.set_default_preview(payload["inspection_preview"]["qimg"])
    qtbot.keyClicks(browser.filter_edit, "second")
    assert browser.table.rowCount() == 1
    _click_row(qtbot, browser, 0)
    assert emitted[-1].pixelColor(50, 5) != QColor("black")
    assert emitted[-1].pixelColor(5, 5) == QColor("black")
    assert "input_image_px" in browser.inspection_label.text()
    assert "source_ref=same" in browser.inspection_label.text()
    assert payload["inspection_preview"]["qimg"].pixelColor(50, 5) == QColor("black")
    browser.mark_stale()
    assert "предыдущего запуска" in browser.inspection_label.text()
    assert browser.table.currentRow() == 0
    browser.retranslate_ui()
    assert browser.table.currentRow() == 0
    assert emitted[-1].pixelColor(50, 5) != QColor("black")
    qtbot.keyClicks(browser.filter_edit, "-no-match")
    assert browser.table.rowCount() == 0
    assert emitted[-1] is payload["inspection_preview"]["qimg"]


def test_detection_text_without_geometry_is_not_interpreted_as_coordinates(qtbot):
    browser = StructuredPayloadBrowser()
    qtbot.addWidget(browser)
    payload = _payload()
    payload["table"].pop("row_geometry")
    table = payload_inspector._extract_table_from_payload(payload, default_key="detections")
    browser.set_tables([table])
    browser.set_default_preview(payload["inspection_preview"]["qimg"])
    emitted = []
    browser.previewChanged.connect(emitted.append)
    browser.table.setCurrentCell(0, 0)
    browser.table.selectRow(0)
    assert "не объявлено" in browser.inspection_label.text()
    assert emitted[-1] is payload["inspection_preview"]["qimg"]


def test_nested_trace_is_read_only_and_error_navigation_clears_filter(qtbot, monkeypatch):
    payload = _payload()
    image = payload["inspection_preview"]["qimg"]
    entry = {"id": "batch", "nested_runs_omitted": 5, "nested_runs": [
        {"index": 0, "label": "object-a", "status": "ok", "trace": [
            {"id": "nested-ok", "title": "Success", "runtime_state": "executed", "qimg": image}], "edge_payloads": []},
        {"index": 1, "label": "object-b", "status": "error", "trace": [
            {"id": "nested-error", "title": "Failed detector", "runtime_state": "error", "state_reason": "Model unavailable",
             "input_payloads": [], "output_payloads": [], "nested_runs": [
                 {"label": "inner", "status": "error", "trace": [{"id": "deep", "runtime_state": "error", "error": "deep failure"}]}]}]}]}
    monkeypatch.setattr(payload_inspector, "get_node_trace_map", lambda panel: {"batch": entry})
    tables = payload_inspector.get_node_payload_tables(object(), "batch")
    assert len(tables) == 3
    assert "object-b / inner" in tables[2].title
    assert "Не показано запусков: 5" in tables[0].summary
    browser = StructuredPayloadBrowser()
    qtbot.addWidget(browser)
    browser.resize(850, 600)
    browser.show()
    browser.set_tables(tables)
    browser.table.setCurrentCell(0, 0)
    browser.table.selectRow(0)
    assert browser.row_details.isReadOnly()
    assert "не запускает" in browser.row_details.toPlainText()
    qtbot.keyClicks(browser.filter_edit, "unmatched")
    assert browser.table.rowCount() == 0
    qtbot.mouseClick(browser.next_error_btn, Qt.MouseButton.LeftButton)
    assert browser.filter_edit.text() == ""
    assert browser.table_selector.currentIndex() == 1
    assert browser.table.currentRow() == 0
    assert "Model unavailable" in browser.row_details.toPlainText()
    qtbot.mouseClick(browser.next_error_btn, Qt.MouseButton.LeftButton)
    assert browser.table_selector.currentIndex() == 2
    assert "deep failure" in browser.row_details.toPlainText()
    assert entry["nested_runs"][1]["trace"][0]["runtime_state"] == "error"


def test_real_host_row_selection_changes_preview_without_graph_mutation(qtbot):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QWidget
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

    class Panel(QWidget):
        result_ready = Signal(object)

    panel = Panel()
    panel._pipeline_frame = CVFrame(metrics={"runtime": "advanced_method_flow"})
    panel._pipeline_step_previews = []
    host = AdvancedCVMethodFlowHost(panel)
    qtbot.addWidget(panel)
    qtbot.addWidget(host)
    host.resize(1200, 900)
    host.show()
    payload = _payload()
    node_id = host.get_graph_spec().nodes[0].id
    panel._pipeline_step_previews = [{"id": node_id, "title": "Detector", "runtime_state": "executed",
                                     "qimg": payload["inspection_preview"]["qimg"], "output_payloads": [payload]}]
    panel.result_ready.emit({"kind": "cv_result"})
    host.graph_view.select_node(node_id)
    host.inspectors_dock.show()
    host.payload_tabs.setCurrentWidget(host.payload_browser)
    qtbot.waitUntil(lambda: host.payload_browser.table.rowCount() == 2)
    before = serialize_graph_spec(host.get_graph_spec())
    changed = []
    host.changed.connect(lambda: changed.append(True))
    original = host.selection_preview.pixmap().toImage()
    _click_row(qtbot, host.payload_browser, 1)
    qtbot.waitUntil(lambda: host.payload_browser.table.currentRow() == 1)
    assert host.selection_preview.pixmap().toImage() != original
    assert "source_ref=same" in host.payload_browser.inspection_label.text()
    assert serialize_graph_spec(host.get_graph_spec()) == before
    assert changed == []
    assert payload["inspection_preview"]["qimg"].pixelColor(50, 5) == QColor("black")
    host.close()
    panel.close()
