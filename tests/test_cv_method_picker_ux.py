from types import SimpleNamespace

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
from screen_selector.cv.pipeline.ui.step_previews import StepPreviewsPanel


def test_picker_filters_categories_and_disables_add_for_empty_or_blocked_selection(qtbot):
    catalog = get_graph_node_catalog()
    dialog = QuickAddNodeDialog(
        [(key, catalog[key]) for key in ("preprocess_grayscale", "canny", "invert_mask")],
        blocked_reasons={"invert_mask": "Нужна маска"},
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.search_edit.setText("type:invert_mask")
    assert dialog.list_widget.count() == 1
    assert "Нужна маска" in dialog.details_label.text()
    assert not dialog.add_button.isEnabled()
    qtbot.keyClick(dialog.search_edit, Qt.Key.Key_Return)
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.isVisible()

    dialog.search_edit.setText("zzzz-nothing")
    assert dialog.list_widget.count() == 0
    assert not dialog.empty_label.isHidden()
    assert not dialog.add_button.isEnabled()
    assert not dialog.selected_node_type()

    dialog.search_edit.clear()
    category = catalog["canny"].category
    dialog.category_box.setCurrentIndex(dialog.category_box.findData(category))
    assert dialog.list_widget.count() > 0
    assert all(catalog[dialog.list_widget.item(index).data(Qt.ItemDataRole.UserRole)].category == category
               for index in range(dialog.list_widget.count()))
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.category_box.currentData() == category
    qtbot.keyClick(dialog.search_edit, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_picker_task_search_shows_result_limit_and_clears_details(qtbot, monkeypatch):
    catalog = get_graph_node_catalog()
    dialog = QuickAddNodeDialog(
        [(key, catalog[key]) for key in ("before_after_diff", "connected_components", "template_match")],
        favorite_node_types=("template_match",),
        recent_node_types=("connected_components",),
    )
    qtbot.addWidget(dialog)
    translated = {"enabled": False}
    source_purpose = "Сравнить текущий кадр с изображением «до»."
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog.QCoreApplication.translate",
        lambda context, source: (
            "Compare the current frame with a before image."
            if translated["enabled"] and context == "CVOperationDiscovery" and source == source_purpose
            else source
        ),
    )
    dialog.show()
    dialog.search_edit.setText("что изменилось")
    assert dialog.list_widget.count() == 1
    assert dialog.selected_node_type() == "before_after_diff"
    assert "Технический ID: before_after_diff" in dialog.details_label.text()
    assert "Назначение:" in dialog.details_label.text()
    assert "Результат:" in dialog.details_label.text()
    assert "Ограничение:" in dialog.details_label.text()

    translated["enabled"] = True
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert "Compare the current frame" in dialog.details_label.text()

    dialog.search_edit.setText("посчитать объекты")
    assert dialog.selected_node_type() == "connected_components"
    assert "число принятых областей" in dialog.details_label.text()

    dialog.search_edit.setText("type:template_match")
    assert dialog.selected_node_type() == "template_match"
    assert "★" in dialog.list_widget.currentItem().text()
    assert dialog.add_button.isEnabled()

    dialog.search_edit.setText("absent operation")
    assert dialog.list_widget.count() == 0
    assert not dialog.details_title.text()
    assert not dialog.details_label.text()
    assert not dialog.add_button.isEnabled()

    dialog.search_edit.clear()
    assert dialog.list_widget.count() == 3
    assert dialog.selected_node_type()


def test_picker_prioritizes_favorites_after_search_relevance(qtbot):
    favorite = SimpleNamespace(title="Match extra", category="general")
    preferred = SimpleNamespace(title="Match", category="general")
    dialog = QuickAddNodeDialog(
        [("favorite", favorite), ("preferred", preferred)],
        favorite_node_types=("favorite",),
        preferred_node_types=("preferred",),
    )
    qtbot.addWidget(dialog)

    assert dialog.list_widget.item(0).data(Qt.ItemDataRole.UserRole) == "favorite"
    dialog.search_edit.setText("match")
    assert dialog.list_widget.item(0).data(Qt.ItemDataRole.UserRole) == "preferred"


def test_pipeline_picker_inserts_after_selection_and_selects_new_step(qtbot, monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    panel = QWidget()
    qtbot.addWidget(panel)
    editor = PipelineEditor(panel)
    qtbot.addWidget(editor)
    editor.hydrate_spec(PipelineSpec(steps=[
        StepSpec(id="first", type="preprocess_grayscale"),
        StepSpec(id="last", type="canny"),
    ]))
    editor._select_step_id("first")

    def choose_blur(dialog):
        dialog.search_edit.setText("type:preprocess_gaussian_blur")
        assert dialog.add_button.isEnabled()
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(QuickAddNodeDialog, "exec", choose_blur)
    editor._on_add_step_clicked()
    assert [step.type for step in editor.get_spec().steps] == [
        "preprocess_grayscale", "preprocess_gaussian_blur", "canny",
    ]
    assert editor._get_selected_step().type == "preprocess_gaussian_blur"


def test_step_previews_empty_trace_lifecycle_and_thumbnail_label(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    assert not panel.empty_label.isHidden()
    image = QImage(100, 60, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.blue)
    panel.set_trace([{
        "idx": 1, "type": "canny", "qimg": image,
        "debug": {"preview_projection": {"kind": "thumbnail", "source_size": [1000, 600]}},
    }])
    assert panel.empty_label.isHidden()
    assert len(panel.stages) == 1
    QApplication.sendEvent(panel, QEvent(QEvent.Type.LanguageChange))
    assert len(panel.stages) == 1
    assert "1000" in panel.image_info.text()
    panel.set_trace([{"idx": 1, "type": "text_ocr", "qimg": None}])
    assert not panel.empty_label.isHidden()
    assert "В этом запуске" in panel.empty_label.text()
    panel.clear()
    assert "Запустите" in panel.empty_label.text()
    assert not panel.stages
    assert panel.image_view.image is None


def test_first_preview_fits_current_viewport_and_tracks_resize(qtbot):
    panel = StepPreviewsPanel()
    qtbot.addWidget(panel)
    panel.resize(800, 600)
    panel.show()
    QApplication.processEvents()
    image = QImage(512, 288, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.blue)
    panel.set_trace([{"idx": 1, "type": "canny", "qimg": image}])
    QApplication.processEvents()
    scale = panel.image_view.transform().m11()
    assert panel.image_view.image.size() == image.size()
    panel.resize(300, 450)
    QApplication.processEvents()
    assert panel.image_view.transform().m11() < scale
    assert panel.image_view.horizontalScrollBar().maximum() == 0
    assert panel.width() <= 320
