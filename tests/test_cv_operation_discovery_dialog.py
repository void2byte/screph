"""Widget regressions for discovery; require the project's PySide6/pytest-qt."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog


def _entries():
    image = SimpleNamespace(kind="image", key="image", label="Image", optional=False)
    def item(title, output, category):
        result = SimpleNamespace(kind=output, key=output, label=output, optional=False)
        return SimpleNamespace(title=title, category=category, inputs=(image,), outputs=(result,))
    return [
        ("canny", item("Canny", "mask", "edges")),
        ("text_ocr", item("Text / OCR", "text", "text")),
        ("template_match", item("Template Match", "detections", "gui")),
    ]


def test_task_query_and_collection_filter(qtbot):
    dialog = QuickAddNodeDialog(_entries(), favorite_node_types=("text_ocr",))
    qtbot.addWidget(dialog)
    dialog.search_edit.setText("прочитать текст out:text")
    dialog.collection_box.setCurrentIndex(dialog.collection_box.findData("favorites"))
    assert dialog.list_widget.count() == 1
    assert dialog.selected_node_type() == "text_ocr"
    dialog.search_edit.setText("out:mask")
    assert dialog.list_widget.count() == 0
    assert not dialog.add_button.isEnabled()
    dialog.collection_box.setCurrentIndex(0)
    assert dialog.selected_node_type() == "canny"


def test_favorite_removal_updates_filtered_list(qtbot):
    dialog = QuickAddNodeDialog(_entries(), favorite_node_types=("canny",))
    qtbot.addWidget(dialog)
    dialog.collection_box.setCurrentIndex(dialog.collection_box.findData("favorites"))
    qtbot.mouseClick(dialog.toggle_favorite_btn, Qt.MouseButton.LeftButton)
    assert dialog.favorite_node_types() == []
    assert dialog.list_widget.count() == 0
    assert dialog.selected_node_type() == ""
    assert not dialog.add_button.isEnabled()


def test_enter_cannot_accept_blocked_search_result(qtbot):
    dialog = QuickAddNodeDialog(_entries(), blocked_reasons={"text_ocr": "OCR runtime missing"})
    qtbot.addWidget(dialog)
    accepted = []
    dialog.accepted.connect(lambda: accepted.append(True))
    dialog.search_edit.setText("прочитать текст out:text")
    assert not dialog.add_button.isEnabled()
    qtbot.keyClick(dialog.search_edit, Qt.Key.Key_Return)
    assert accepted == []
    dialog.search_edit.setText("type:canny out:mask")
    qtbot.keyClick(dialog.search_edit, Qt.Key.Key_Return)
    assert accepted == [True]


def test_language_change_preserves_discovery_state(qtbot):
    dialog = QuickAddNodeDialog(_entries(), recent_node_types=("text_ocr",))
    qtbot.addWidget(dialog)
    dialog.collection_box.setCurrentIndex(dialog.collection_box.findData("recent"))
    dialog.search_edit.setText("out:text")
    dialog.collection_box.setAccessibleName("stale")
    dialog.search_hint.setText("stale")
    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.collection_box.currentData() == "recent"
    assert dialog.search_edit.text() == "out:text"
    assert dialog.selected_node_type() == "text_ocr"
    assert dialog.collection_box.accessibleName() != "stale"
    assert dialog.search_hint.text() != "stale"
