"""InfoPanel editing, narrow layout and selection projection regressions."""

from pathlib import Path
from types import SimpleNamespace
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QFont, QFontDatabase, QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QScrollArea

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.ui.info_panel.controllers.inspector_actions import selection
from screen_selector.selector.ui.info_panel.views.edge_properties_widget import EdgePropertiesWidget
from screen_selector.selector.ui.info_panel.views.element_properties_widget import (
    AnnotationEditorDialog, ElementPropertiesWidget,
)
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView


@pytest.fixture
def ui_font(qapp):
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
        return QFont("Segoe UI", 9)
    return qapp.font()


def test_annotation_actions_fit_inside_field_without_covering_text(qtbot, ui_font):
    widget = ElementPropertiesWidget()
    widget.setFont(ui_font)
    qtbot.addWidget(widget)
    widget.resize(280, 190)
    widget.set_element_data("\n".join(f"Line {index}" for index in range(40)))
    widget.show()
    editor = widget.main_annotation_edit
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.ensureCursorVisible()
    qtbot.waitUntil(lambda: editor.verticalScrollBar().maximum() > 0)

    assert widget.width() == 280
    assert editor.width() == widget.width()
    assert editor.rect().contains(editor.action_footer.geometry())
    assert not editor.viewport().geometry().intersects(editor.action_footer.geometry())
    assert editor.viewport().rect().contains(editor.cursorRect())
    for button in (widget.open_annotation_editor_button, widget.main_annotation_voice_button):
        assert button.parentWidget() is editor.action_footer
        assert editor.action_footer.rect().contains(button.geometry())

    widget.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is widget.open_annotation_editor_button
    qtbot.keyClick(widget.open_annotation_editor_button, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is widget.main_annotation_voice_button
    requested = []
    widget.main_annotation_voice_requested.connect(lambda: requested.append(True))
    qtbot.keyClick(widget.main_annotation_voice_button, Qt.Key.Key_Space)
    assert requested == [True]


def test_annotation_paste_and_ocr_preserve_literal_text(qtbot):
    widget = ElementPropertiesWidget()
    qtbot.addWidget(widget)
    widget.set_element_data("", ocr_text="<b>OCR text</b>", ui_label="<input>")
    mime = QMimeData()
    mime.setHtml("<b>formatted</b>")
    mime.setText("plain")
    widget.main_annotation_edit.insertFromMimeData(mime)
    assert widget.main_annotation_edit.toPlainText() == "plain"
    assert widget.ocr_text_edit.toPlainText() == "<b>OCR text</b>"
    assert widget.ui_label_edit.toPlainText() == "<input>"


def test_annotation_dialog_saves_from_keyboard(qtbot):
    dialog = AnnotationEditorDialog("annotation")
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    dialog.text_editor.setFocus()
    qtbot.waitUntil(dialog.text_editor.hasFocus)
    with qtbot.waitSignal(dialog.accepted):
        qtbot.keyClick(dialog.text_editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.annotation_text() == "annotation"


def test_relation_echo_preserves_caret_undo_and_endpoint_choice(qtbot):
    widget = EdgePropertiesWidget()
    qtbot.addWidget(widget)
    edge = Edge(id="edge", source=EdgeEndpoint.element("1"), target=EdgeEndpoint.element("2"), description="abcd")
    options = [("element", "1", "First"), ("element", "2", "Second")]
    widget.set_edge(edge, endpoint_options=options)
    widget.endpoint_combo.setCurrentIndex(1)

    def echo(text):
        edge.description = text
        widget.set_edge(edge, endpoint_options=options)

    widget.description_changed.connect(echo)
    cursor = widget.description_edit.textCursor()
    cursor.setPosition(2)
    widget.description_edit.setTextCursor(cursor)
    widget.description_edit.insertPlainText("X")
    assert widget.description_edit.toPlainText() == "abXcd"
    assert widget.description_edit.textCursor().position() == 3
    assert widget.endpoint_combo.currentData() == ("element", "2")
    widget.description_edit.undo()
    assert edge.description == "abcd"
    assert widget.properties_edit.isHidden()


@pytest.mark.parametrize("width", [320, 360])
def test_info_panel_respects_working_minimum_for_elements_and_relations(
    qtbot, monkeypatch, tmp_path, ui_font, width,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(None)
    view.setFont(ui_font)
    view.show_element_tree_tab()
    view.show_subject_details("element")
    view.set_selection_area_actions_state(selected=True, is_area=True)
    view._set_section_heights(properties=110)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(view)
    scroll.resize(width, 640)
    scroll.show()
    qtbot.waitUntil(lambda: view.element_properties.isVisible()
        and view.element_properties.height() >= view.element_properties.minimumSizeHint().height())
    assert scroll.horizontalScrollBar().maximum() == 0
    assert view.element_properties.height() >= view.element_properties.minimumSizeHint().height()
    assert view.element_properties.main_annotation_edit.height() >= view.element_properties.main_annotation_edit.minimumSizeHint().height()

    edge = Edge(id="edge", source=EdgeEndpoint.element("1"), target=EdgeEndpoint.element("2"), description="Relation", properties={"role": "primary"})
    view.set_edge_data(edge, source_text="Source", target_text="Target")
    view.show_subject_details("edge")
    qtbot.waitUntil(lambda: view.edge_properties.isVisible()
        and view.edge_properties.height() >= view.edge_properties.minimumSizeHint().height())
    assert scroll.horizontalScrollBar().maximum() == 0
    assert view.edge_properties.height() >= view.edge_properties.minimumSizeHint().height()
    for field in (view.edge_properties.description_edit, view.edge_properties.properties_edit):
        assert field.height() >= field.minimumHeight()
        assert view.edge_properties.rect().contains(field.geometry())
    assert view.edge_properties.description_edit.geometry().bottom() < view.edge_properties.properties_label.geometry().top()


def test_tree_search_does_not_emit_a_selection_or_lose_it(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(None)
    qtbot.addWidget(view)
    elements = {
        "1": ScreenElement(id="1", name="Root", x1=0, y1=0, x2=100, y2=100),
        "2": ScreenElement(id="2", name="Checkout", parent_id="1", x1=5, y1=5, x2=20, y2=20),
    }
    view.update_element_tree_display(elements, "2")
    view.show_element_tree_tab()
    view.show()
    view.activateWindow()
    requested = []
    view.tree_element_selected.connect(requested.append)
    assert not view.element_tree_block.search_edit.isVisible()
    assert not view.element_tree_block.search_button.icon().isNull()
    qtbot.mouseClick(view.element_tree_block.search_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(view.element_tree_block.search_edit.hasFocus)
    view.element_tree_block.search_edit.setText("Checkout")
    assert view.element_tree.filter_counts() == (1, 2)
    assert "1" in view.element_tree_block.status_label.text()
    assert view.element_tree.element_item_map["1"].isExpanded()
    view.element_tree_block.search_edit.setText("nothing matches")
    assert view.element_tree.filter_counts() == (0, 2)
    qtbot.keyClick(view.element_tree_block.search_edit, Qt.Key.Key_Escape)
    assert not view.element_tree_block.search_edit.isVisible()
    assert not view.element_tree_block.search_edit.text()
    assert not view.element_tree_block.search_button.isChecked()
    assert view.element_tree.filter_counts() == (2, 2)
    qtbot.waitUntil(view.element_tree.hasFocus)
    assert view.element_tree.currentItem().text(view.element_tree.COL_ID) == "2"
    assert requested == []
    qtbot.keyClick(view.element_tree, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(view.element_tree_block.search_edit.hasFocus)
    view.element_tree_block.search_edit.setText("Checkout")
    qtbot.mouseClick(view.element_tree_block.search_button, Qt.MouseButton.LeftButton)
    assert not view.element_tree_block.search_edit.isVisible()
    assert view.element_tree.filter_counts() == (2, 2)
    qtbot.mouseClick(view.element_tree_block.search_button, Qt.MouseButton.LeftButton)
    view.element_tree_block.search_edit.setText("Checkout")
    view.clear_all_ui()
    assert not view.element_tree_block.search_edit.text()
    assert not view.element_tree_block.search_edit.isVisible()


def test_projected_edge_selection_keeps_focus_and_does_not_clear_canvas(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(None)
    qtbot.addWidget(view)
    edge = Edge(id="edge", source=EdgeEndpoint.element("1"), target=EdgeEndpoint.element("2"))
    owner = SimpleNamespace(
        view=view, main_window=SimpleNamespace(canvas_controller=None),
        _edges_map=lambda: {edge.id: edge},
        _format_edge_endpoint=lambda endpoint: endpoint.id,
        _edge_endpoint_options=lambda: [],
    )
    requested = []
    view.tree_element_selected.connect(requested.append)
    selection.update_for_new_edge_selection(owner, edge.id)
    assert requested == []
    assert owner.current_selected_edge_id == edge.id
    assert view.persisted_focused_subject() == ("edge", edge.id)
    assert view.element_graph.graph_view._selected_edge_id == edge.id
    assert view.element_graph.selection_label.text() == view.element_graph.tr("Выбрана связь")
