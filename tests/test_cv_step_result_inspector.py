from PySide6.QtCore import QEvent, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor, QImage, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid
from pathlib import Path
import pytest

from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
from screen_selector.cv.pipeline.ui.step_previews import StepPreviewsPanel


@pytest.fixture(autouse=True)
def native_test_font(qapp):
    # Offscreen Windows Qt does not discover system fonts by itself.
    original = qapp.font()
    font = Path("C:/Windows/Fonts/segoeui.ttf")
    if font.exists():
        assert QFontDatabase.addApplicationFont(str(font)) >= 0
        qapp.setFont(QFont("Segoe UI", 10))
    yield
    qapp.setFont(original)


def _image(color, width=80, height=60):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def _port(name, color, *, available=True):
    return {"port_key": name, "label": name, "kind": "image", "available": available,
            "preview_qimg": _image(color)}


def _multiport():
    return [{"id": "split", "type": "threshold", "runtime_state": "executed",
             "input_payloads": [_port("source", "red")],
             "output_payloads": [_port("image", "green"), _port("mask", "blue")]},
            {"id": "data", "type": "text_ocr", "runtime_state": "error",
             "state_reason": "OCR unavailable", "issues": [{"message": "Missing model"}],
             "output_payloads": [{"port_key": "text", "kind": "text", "available": False,
                                  "table": {"rows": []}}]}]


def _select_material(panel, direction, name):
    index = panel._find_data(panel.material_box, (direction, name))
    assert index >= 0
    panel.material_box.setCurrentIndex(index)


def test_named_ports_keep_exact_frozen_pixels_and_missing_data_never_reuse_them(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    trace = _multiport()
    panel.set_trace(trace)
    trace[0]["output_payloads"][0]["preview_qimg"].fill(QColor("black"))
    assert panel.image_view.image.pixelColor(0, 0) == QColor("green")
    _select_material(panel, "output", "mask")
    assert panel.image_view.image.pixelColor(0, 0) == QColor("blue")
    _select_material(panel, "input", "source")
    assert panel.image_view.image.pixelColor(0, 0) == QColor("red")
    panel.select_stage("data")
    assert panel.image_view.image is None
    assert "OCR unavailable" in panel.metadata_label.text()
    assert "Missing model" in panel.details.toPlainText()
    assert not panel.details.isHidden()
    assert not panel.compare_check.isEnabled()
    assert panel.reference_view.image is None


def test_input_image_is_not_presented_as_missing_output(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    panel.set_trace([{"id": "failed", "type": "canny", "status": "error",
                      "input_payloads": [_port("image", "red")],
                      "output_payloads": [_port("image", "blue", available=False)]}])
    assert panel.material_box.currentData() == ("output", "image")
    assert panel.image_view.image is None
    assert not panel.compare_check.isEnabled()
    _select_material(panel, "input", "image")
    assert panel.image_view.image.pixelColor(0, 0) == QColor("red")
    assert not panel.compare_check.isEnabled()  # Only this one actual image exists.


def test_comparison_selects_distinct_named_material_and_refreshes_same_run_images(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    trace = _multiport()
    panel.set_trace(trace)
    panel.compare_check.setChecked(True)
    assert panel.comparison_box.currentData() == ("split", ("input", "source"))
    assert panel.reference_view.image.pixelColor(0, 0) == QColor("red")
    _select_material(panel, "input", "source")
    assert panel.comparison_box.currentData() != ("split", ("input", "source"))
    reference_index = panel._find_data(panel.comparison_box, ("split", ("output", "mask")))
    panel.comparison_box.setCurrentIndex(reference_index)
    assert panel.reference_view.image.pixelColor(0, 0) == QColor("blue")
    trace[0]["output_payloads"][1]["preview_qimg"] = _image("yellow")
    panel.set_trace(trace)
    assert panel.reference_view.image.pixelColor(0, 0) == QColor("yellow")
    panel.clear()
    assert panel.reference_view.image is None
    assert panel.image_view.image is None


def test_selection_missing_stage_and_language_change_preserve_identity(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    selected = []
    panel.stage_selected.connect(selected.append)
    panel.set_trace(_multiport())
    panel.select_stage("split")
    _select_material(panel, "output", "mask")
    panel.mark_stale()
    QApplication.sendEvent(panel, QEvent(QEvent.Type.LanguageChange))
    assert panel.selected_stage_id == "split"
    assert panel.material_box.currentData() == ("output", "mask")
    assert panel._stale
    assert not selected
    qtbot.mouseClick(panel.next_button, Qt.MouseButton.LeftButton)
    assert selected == ["data"]
    panel.select_stage("new-step")
    assert panel.selected_stage_id == ""
    assert panel.image_view.image is None
    panel.set_trace(_multiport())
    assert panel.image_view.image is None  # No implicit fallback to another step.


def test_republishing_results_invalidates_old_combo_item_wrappers(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    panel.set_trace(_multiport())
    for _ in range(5):
        old_items = [combo.model().item(row)
                     for combo in (panel.stage_box, panel.material_box, panel.comparison_box)
                     for row in range(combo.count())]
        panel.set_trace(_multiport())
        assert all(not isValid(item) for item in old_items)
        assert panel.image_view.image.pixelColor(0, 0) == QColor("green")
    panel.clear()


def test_linear_card_and_result_navigation_select_each_other_without_editing(qtbot, monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    owner = QWidget()
    qtbot.addWidget(owner)
    owner._pipeline_step_previews = [
        {"id": "first", "type": "preprocess_grayscale", "qimg": _image("red")},
        {"id": "last", "type": "canny", "qimg": _image("blue")},
    ]
    editor = PipelineEditor(owner)
    qtbot.addWidget(editor)
    editor.hydrate_spec(PipelineSpec(steps=[
        StepSpec(id="first", type="preprocess_grayscale"), StepSpec(id="last", type="canny"),
    ]))
    changes = []
    editor.changed.connect(lambda: changes.append(True))
    editor.refresh_step_previews()
    editor.steps_list.setCurrentRow(1)
    assert editor.step_previews.selected_stage_id == "last"
    assert editor.step_previews.image_view.image.pixelColor(0, 0) == QColor("blue")
    editor.step_previews.stage_box.setCurrentIndex(0)
    assert editor._get_selected_step().id == "first"
    assert not changes
    editor._on_step_param_changed("last", "threshold1", 60)
    assert editor.step_previews._stale
    qtbot.mouseClick(editor.show_step_results_btn, Qt.MouseButton.LeftButton)
    assert editor.step_previews._stale
    editor.refresh_step_previews()
    assert not editor.step_previews._stale


def test_compact_inspector_keeps_controls_and_comparison_in_bounds(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    panel.set_trace(_multiport())
    panel.resize(340, 800)
    panel.show()
    panel.compare_check.setChecked(True)
    QApplication.processEvents()
    assert panel.width() <= 340
    assert panel.image_splitter.orientation() == Qt.Orientation.Vertical
    assert panel.image_view.width() >= 230
    assert panel.reference_view.width() >= 230
    for control in (panel.stage_box, panel.material_box, panel.comparison_box):
        assert control.geometry().right() <= panel.width()
    panel.resize(900, 800)
    QApplication.processEvents()
    assert panel.image_splitter.orientation() == Qt.Orientation.Horizontal
    panel.resize(340, 800)
    QApplication.processEvents()
    assert panel.width() <= 340
    assert panel.image_splitter.orientation() == Qt.Orientation.Vertical


def test_result_combos_expand_without_exceeding_qt_maximum(qtbot):
    app = QApplication.instance()
    original_style = app.styleSheet()
    warnings = []
    previous_handler = qInstallMessageHandler(
        lambda _kind, _context, message: warnings.append(message)
    )
    try:
        app.setStyleSheet("QComboBox { max-width: 300px; }")
        panel = StepPreviewsPanel()
        qtbot.addWidget(panel)
        panel.set_trace(_multiport())
        panel.resize(900, 800)
        panel.show()
        QApplication.processEvents()
        assert panel.stage_box.width() > 300
        assert all(box.maximumWidth() == 16777215 for box in (
            panel.stage_box, panel.material_box, panel.comparison_box,
        ))
        assert not any("QWidget::setMaximumSize" in message for message in warnings)
    finally:
        app.setStyleSheet(original_style)
        qInstallMessageHandler(previous_handler)


def _contour_trace(count=8):
    table = dict(format="screph.cv.contour-measurements.v1", coordinate_space="stage_px",
                 total_count=count, shown_count=count, invalid_count=0, truncated=False,
                 rows=[dict(id=i + 1, area_px2=100.25 + i, perimeter_px=50.125 + i,
                            circularity=None if i == 0 else .7 + i / 100) for i in range(count)])
    return [{"id": "contours", "type": "contours", "status": "ok", "qimg": _image("yellow"),
             "output_payloads": [{"port_key": "contours", "kind": "contours", "available": True,
                                  "preview_qimg": _image("green"), "table": table}],
             "input_payloads": [_port("source", "red")]}]


def test_contour_measurements_follow_current_material_without_mutating_result(qtbot):
    from PySide6.QtWidgets import QAbstractItemView
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    trace = _contour_trace()
    panel.set_trace(trace)
    measurements = panel.contour_measurements
    assert measurements.table.rowCount() == 8
    assert "Контуров: 8" in measurements.summary.text()
    assert measurements.table.item(0, 1).text() == "100.25"
    assert measurements.table.item(0, 3).text() == "—"
    assert measurements.table.item(1, 3).data(Qt.ItemDataRole.UserRole) == .71
    assert measurements.table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    trace[0]["output_payloads"][0]["table"]["rows"][1]["circularity"] = .1
    assert measurements.table.item(1, 3).data(Qt.ItemDataRole.UserRole) == .71
    panel.mark_stale()
    assert "предыдущий запуск" in panel.run_label.text()
    _select_material(panel, "input", "source")
    assert measurements.isHidden()
    assert measurements.table.rowCount() == 0
    panel.clear()
    assert measurements.summary.text() == ""


def test_contour_empty_result_is_visible_and_compact_table_can_collapse(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    panel.set_trace(_contour_trace(0))
    panel.resize(340, 800)
    panel.show()
    QApplication.processEvents()
    measurements = panel.contour_measurements
    assert panel.width() <= 340
    assert not measurements.isHidden()
    assert "Контуров: 0" in measurements.summary.text()
    assert measurements.table.rowCount() == 0
    assert panel.image_view.image is not None
    qtbot.mouseClick(measurements.toggle, Qt.MouseButton.LeftButton)
    assert measurements.table.isHidden()
    assert not measurements.summary.isHidden()
    QApplication.sendEvent(panel, QEvent(QEvent.Type.LanguageChange))
    assert not measurements.toggle.isChecked()
    assert measurements.table.accessibleName()
    assert panel.material_box.currentData() == ("output", "contours")
    assert panel.width() <= 340


def test_unknown_measurement_format_remains_data_not_guessed_measurements(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    trace = _contour_trace()
    trace[0]["output_payloads"][0]["table"]["format"] = "unrelated"
    panel.set_trace(trace)
    assert panel.contour_measurements.isHidden()
    assert "unrelated" in panel.details.toPlainText()


def test_hover_prefers_measured_contour_image_and_preserves_other_preview_default(qtbot):
    from screen_selector.cv.pipeline.stage_gallery import StageHoverPreview
    from screen_selector.cv.pipeline.ui.step_result_model import collect_step_results
    owner = QWidget()
    qtbot.addWidget(owner)
    popup = StageHoverPreview(owner)
    popup._set_stage_result(collect_step_results(_contour_trace())[0])
    assert popup.result_inspector.material_box.currentData() == ("output", "contours")
    assert popup.image_view.image.pixelColor(0, 0) == QColor("green")
    assert popup.result_inspector.contour_measurements.table.rowCount() == 8
    other = collect_step_results([{"id": "canny", "type": "canny", "qimg": _image("blue")}])[0]
    popup._set_stage_result(other)
    assert popup.result_inspector.material_box.currentData() == ("preview", "")
    assert popup.image_view.image.pixelColor(0, 0) == QColor("blue")
    assert popup.result_inspector.contour_measurements.isHidden()


def test_malformed_measurement_row_falls_back_and_graph_points_stay_inspectable(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    trace = _contour_trace()
    table = trace[0]["output_payloads"][0]["table"]
    table["rows"][0]["points"] = [[12.5, 7.25]]
    panel.set_trace(trace)
    assert not panel.contour_measurements.isHidden()
    assert "12.5" in panel.details.toPlainText()
    assert "исходных пикселях шага" in panel.contour_measurements.summary.text()
    del table["rows"][0]["circularity"]
    panel.set_trace(trace)
    assert panel.contour_measurements.isHidden()
    assert "12.5" in panel.details.toPlainText()


def test_contour_card_footer_uses_published_measurements_and_clears(qtbot):
    from types import SimpleNamespace
    from screen_selector.cv.pipeline.ui.step_card import StepCardWidget
    card = StepCardWidget(SimpleNamespace(), StepSpec("contours", "contours_detect"), False)
    qtbot.addWidget(card)
    card.set_runtime_preview(_contour_trace()[0], visible=True)
    assert "Контуров: 8" in card.preview_summary.text()
    assert "Круглость" in card.preview_summary.text()
    card.set_runtime_preview(_contour_trace(0)[0], visible=True)
    assert "Контуров: 0" in card.preview_summary.text()
    card.set_runtime_preview(None, visible=False)
    assert card.preview_summary.isHidden() and card.preview_summary.text() == ""


@pytest.mark.parametrize("host_size", [(1382, 720), (980, 680)])
def test_contour_popup_native_gallery_geometry_keeps_image_and_measurements_readable(qtbot, host_size):
    from types import SimpleNamespace
    from PySide6.QtCore import QPoint, QRect
    from screen_selector.cv.pipeline.stage_gallery import PipelineStageGalleryDialog, collect_stage_gallery_snapshot
    from screen_selector.cv.pipeline.registry import get_step_title

    trace = _contour_trace()
    trace[0].update(type="contours_detect", title="contours_detect")
    trace[0]["output_payloads"][0]["preview_qimg"] = _image("green", 512, 244)
    source = SimpleNamespace(_pipeline_step_previews=trace,
        _pipeline_frame=SimpleNamespace(metrics={"runtime": "linear_pipeline"}))
    snapshot = collect_stage_gallery_snapshot(source, expected_source="linear")
    assert snapshot.items[0].title == get_step_title("contours_detect")
    gallery = PipelineStageGalleryDialog()
    qtbot.addWidget(gallery)
    editor = QWidget()
    gallery.set_context(panel=source, source="linear", provider=lambda: snapshot, editor_widget=editor)
    gallery.refresh()
    gallery.show()
    gallery.resize(*host_size)
    QApplication.processEvents()
    origin = QRect(gallery.editor_pane.mapTo(gallery, QPoint(40, 40)), editor.size())
    gallery._pin_hover(0, origin)
    popup = gallery._hover_popup
    qtbot.waitUntil(lambda: popup.geometry() == popup._geometry_animation.endValue())
    QApplication.processEvents()
    assert gallery.editor_pane.geometry().contains(popup.geometry())
    assert not popup.geometry().intersects(gallery.sidebar.geometry())
    image = popup.image_view
    # Assert displayed picture dimensions, not merely its enclosing viewport.
    assert image.image.width() * image.transform().m11() >= 370
    assert image.image.height() * image.transform().m22() >= 175
    table = popup.result_inspector.contour_measurements.table
    assert table.rowCount() == 8
    assert table.viewport().height() >= 6 * table.rowHeight(0)
    assert not popup.details_label.isVisible()
    assert not popup.meta_label.isVisible()
    assert not popup.result_inspector.details.isVisible()
    assert popup.result_inspector.details.toPlainText()
