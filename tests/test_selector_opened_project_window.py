"""The real window tells the truth about the open project: its name, its changes and its file."""

import hashlib

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.document_access import DocumentAccess
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_image_edit_agent import _window
from tests.test_selector_document_access import open_file
from tests.test_selector_tools_full_set_window import _frames


def _shown(window) -> dict:
    """The open project as the title, the row of the tools panel and an agent see it."""
    return {
        "title": window.windowTitle().partition(" — ")[0],
        "row": window.tools_panel.current_project_label.accessibleName().rpartition(": ")[2],
        "save_mark": not window.tools_panel.save_modified_badge.isHidden(),
        "agent": DocumentAccess(window).inspect()["dirty"],
    }


def test_the_window_follows_a_project_opened_by_an_agent(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1600, 1000)
        window.show()
        canvas, view = window.canvas_controller, window.canvas_view
        ids = {name: element.id for name, element in _frames(window, qtbot).items()}
        files = {name: tmp_path / "projects" / name / f"{name}.json"
                 for name in ("Заказы смены", "订单 [2]")}
        for file in files.values():
            file.parent.mkdir(parents=True)
            assert canvas.save_project(str(file))
        window.mark_clean()

        document = DocumentAccess(window)

        def open_project(file):
            result = open_file(document, file, "project", document.inspect()["revision"],
                               hashlib.sha256(file.read_bytes()).hexdigest())
            assert result["status"] == "applied", result
            # Another project is refused until the timeline of this one is restored.
            qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)

        for name, file in files.items():
            open_project(file)
            opened = {"title": name, "row": name, "save_mark": False, "agent": False}
            qtbot.waitUntil(lambda: _shown(window) == opened, timeout=10000)
        assert not window.has_unsaved_project_changes()

        # A click on the image and a row of the tree move the current element of processing.
        point = view.map_canvas_to_widget(QPointF(330, 240)).toPoint()
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        assert canvas.selection_subject == SelectionSubject.element(ids["large"])
        assert canvas.last_roi_element_id == ids["large"]
        tree = window.info_panel_widget.element_tree
        row = next(row for row in tree._all_items() if tree._subject_id_for_item(row) == ids["small"])
        tree._request_item_selection(row, Qt.KeyboardModifier.NoModifier)
        assert canvas.last_roi_element_id == ids["small"]
        qtbot.wait(50)
        assert _shown(window) == opened

        # An edit marks the project, and undoing it returns to the stored one.
        window.info_panel_controller.update_element_main_annotation(ids["small"], "text")
        assert _shown(window) == {**opened, "title": f"● {name}", "save_mark": True, "agent": True}
        assert window.project_undo_service.undo().ok
        assert _shown(window) == opened

        # A new frame is in no history, yet the file does not have it either.
        frame = QPixmap(640, 360)
        frame.fill(Qt.GlobalColor.darkCyan)
        assert window.screen_capture_widget.add_captured_frame(frame, replace_external=True)
        qtbot.waitUntil(lambda: _shown(window)["title"] == f"● {name}", timeout=10000)
        assert _shown(window)["save_mark"] and window.has_unsaved_project_changes()
        open_project(file)
        qtbot.waitUntil(lambda: _shown(window) == opened, timeout=10000)

        # Somebody moved the file while the user worked in another window.
        file.unlink()
        QApplication.sendEvent(window, QEvent(QEvent.Type.WindowActivate))
        qtbot.waitUntil(lambda: _shown(window)["title"] == f"! {name}", timeout=10000)
    finally:
        window._closing_for_update = True
        window.close()
