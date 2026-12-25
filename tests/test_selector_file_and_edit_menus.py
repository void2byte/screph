"""The File and Edit menus send the commands of the tools panel and of the Canvas."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QUndoStack
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QLineEdit, QMainWindow, QPlainTextEdit, QVBoxLayout, QWidget)

from screen_selector.selector.actions import MainWindowActionHandler
from screen_selector.selector.application.project_state import ProjectState
from screen_selector.selector.application.undo.history_adapters import QUndoStackHistoryAdapter
from screen_selector.selector.application.undo.history_contracts import (
    HistoryKey, HistoryScope, HistoryText)
from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry
from screen_selector.selector.application.undo.undo_router import UndoRouter
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.ui.shell.menu_builder import MenuBuilder
from screen_selector.selector.ui.tools.panel import ToolsPanel
from tests.test_canvas_context_menu import scene  # noqa: F401
from tests.test_canvas_frame_command_guards import polygon
from tests.test_shortcut_service import SettingsAdapter


def _history(owner: str, scope: HistoryScope) -> QUndoStackHistoryAdapter:
    return QUndoStackHistoryAdapter(
        QUndoStack(),
        key=HistoryKey(owner_kind="test", owner_instance_id=owner, project_generation=0, scope=scope),
        context_label=HistoryText.literal(owner))


@pytest.fixture
def window(scene, qtbot, tmp_path, monkeypatch):  # noqa: F811
    """The real menus over a real Canvas, a text field and a panel with its own history."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    canvas, view, *_ = scene
    window = QMainWindow()
    qtbot.addWidget(window)
    window.settings_manager = SettingsAdapter(tmp_path / "settings.json")
    window.tools_panel = ToolsPanel(settings_manager=window.settings_manager)
    qtbot.addWidget(window.tools_panel)
    for name in ("tools_dock", "info_dock", "capture_dock"):
        dock = QDockWidget(window)
        setattr(window, name, dock)
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    window.canvas_controller = canvas
    window.canvas_map_layer = SimpleNamespace(covers_image=False)
    window.project_state = SimpleNamespace(state=ProjectState())
    window.on_settings_requested_callback = Mock()
    window.toggle_full_screen_mode = window.fit_zoom = Mock()
    window.set_pixel_grid_enabled = window._on_tooltips_toggled = Mock()
    window.action_handler = handler = Mock()
    handler.main_window_ref = window
    handler._recent_projects = MainWindowActionHandler._recent_projects
    handler.refresh_recent_projects_menu = (
        lambda: MainWindowActionHandler.refresh_recent_projects_menu(handler))
    handler.get_save_profile.return_value = None
    handler._current_program_mode.return_value = "general"
    window.field, window.panel = QLineEdit("text"), QWidget()
    window.panel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    body = QWidget()
    layout = QVBoxLayout(body)
    for widget in (view, window.field, window.panel):
        layout.addWidget(widget)
    window.setCentralWidget(body)
    window.undo_context_registry = UndoContextRegistry(parent=window)
    window.undo_context_registry.register(_history("Project", HistoryScope.PROJECT), root_widget=window)
    window.undo_context_registry.register(_history("CV graph", HistoryScope.LOCAL), root_widget=window.panel)
    window.undo_router = UndoRouter(window.undo_context_registry, action_parent=window)
    MenuBuilder().build(window)
    window.resize(900, 600)
    window.show()
    window.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    yield window
    window.undo_router.dispose()
    view.setParent(None)  # The Canvas fixture closes its view itself.


def _open_edit_menu(window) -> dict:
    window._selector_edit_menu.aboutToShow.emit()
    return window._selector_edit_commands.actions


def _available(entries) -> set:
    return {name for name, action in entries.items() if action.isEnabled()}


def test_edit_menu_works_with_the_objects_of_the_canvas(window, qtbot):
    canvas = window.canvas_controller
    objects = {(subject.kind, subject.id) for subject in _everything(canvas)}
    canvas.clear_selection_set(reason="test")

    entries = _open_edit_menu(window)
    assert _available(entries) == {"select_all"}
    # Without a hint of its own an action answers with its caption.
    assert {name for name, action in entries.items() if action.toolTip() == action.text()} == {
        "select_all"}
    entries["select_all"].trigger()
    assert {(subject.kind, subject.id) for subject in canvas.selection_set} == objects

    entries = _open_edit_menu(window)
    assert _available(entries) == {"copy", "duplicate", "select_all", "delete"}
    entries["copy"].trigger()
    before = len(canvas.elements_cache) + len(canvas.features_cache)
    entries = _open_edit_menu(window)
    assert "paste" in _available(entries)
    entries["paste"].trigger()
    assert len(canvas.elements_cache) + len(canvas.features_cache) == before + len(objects)

    # The button of the tools panel sends the same request.
    deleted = Mock()
    window.tools_panel.delete_requested.connect(deleted)
    _open_edit_menu(window)["delete"].trigger()
    deleted.assert_called_once_with()

    # The key shown in the menu selects everything too, and no command took it from the Canvas.
    canvas.clear_selection_set(reason="test")
    qtbot.keyClick(canvas.view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert len(canvas.selection_set) == before + len(objects)
    assert all(action.shortcut().isEmpty() for action in entries.values())


def _everything(canvas):
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    return (*map(SelectionSubject.element, canvas.visible_elements_map()),
            *map(SelectionSubject.feature, canvas.visible_features_map()))


def test_edit_menu_works_with_the_text_field_that_has_the_focus(window, qtbot):
    canvas = window.canvas_controller
    canvas.select_all_objects()
    window.field.setFocus()
    qtbot.waitUntil(window.field.hasFocus)
    assert "copy" not in _available(_open_edit_menu(window))  # No text is selected.
    _open_edit_menu(window)["select_all"].trigger()
    assert window.field.selectedText() == "text"

    # Alt moves the focus to the menu bar before the menu opens, and Qt then drops the selection.
    qtbot.keyClick(window.field, Qt.Key.Key_Alt)
    qtbot.waitUntil(window.menuBar().hasFocus)
    entries = _open_edit_menu(window)
    assert {"copy", "paste", "delete"} <= _available(entries)
    deleted = Mock()
    window.tools_panel.delete_requested.connect(deleted)
    entries["delete"].trigger()
    assert window.field.text() == ""
    deleted.assert_not_called()

    window.field.setReadOnly(True)
    assert not {"paste", "delete"} & _available(_open_edit_menu(window))


def test_edit_menu_edits_a_text_of_several_lines(window, qtbot):
    notes = QPlainTextEdit("first\nsecond")
    window.centralWidget().layout().addWidget(notes)
    notes.setFocus()
    qtbot.waitUntil(notes.hasFocus)
    _open_edit_menu(window)["select_all"].trigger()
    _open_edit_menu(window)["delete"].trigger()
    assert notes.toPlainText() == ""


@pytest.mark.parametrize("own", ["history", "delete_key"])
def test_edit_menu_leaves_the_canvas_alone_while_another_panel_is_active(window, qtbot, own):
    window.canvas_controller.select_all_objects()
    focused = window.panel
    if own == "delete_key":  # The timeline: its edits are in the history of the project.
        timeline, focused = QWidget(), QWidget()
        QVBoxLayout(timeline).addWidget(focused)
        focused.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), timeline,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        window.centralWidget().layout().addWidget(timeline)
    focused.setFocus()
    qtbot.waitUntil(focused.hasFocus)

    entries = _open_edit_menu(window)

    assert _available(entries) == {"duplicate"}  # Its caption names the regions.
    assert {entries[name].toolTip() for name in ("copy", "paste", "select_all", "delete")} == {
        "Сейчас активна другая панель. Щёлкните по изображению."}


def test_edit_menu_waits_for_the_tool_that_works_with_the_image(window, qtbot):
    canvas = window.canvas_controller
    canvas.select_all_objects()
    canvas.set_document_tool_handler(SimpleNamespace(
        try_begin_canvas_pointer=Mock(return_value=False),
        handle_canvas_pointer_event=Mock(return_value=False),
        cancel_canvas_interaction=Mock(return_value=True)))
    try:
        assert not _available(_open_edit_menu(window))
        canvas.clear_selection_set(reason="test")
        qtbot.keyClick(canvas.view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        assert not canvas.selection_set  # The key of the entry waits for the tool too.
    finally:
        canvas.set_document_tool_handler(None)


def test_edit_menu_does_not_touch_the_image_under_the_project_map(window):
    window.canvas_controller.select_all_objects()
    window.canvas_map_layer.covers_image = True
    entries = _open_edit_menu(window)
    assert not _available(entries)
    assert {entry.toolTip() for entry in entries.values()} == {
        "Открыт обзор карты. Вернитесь к изображению."}


def test_edit_menu_deletes_the_vertex_that_the_key_deletes(window, scene):  # noqa: F811
    canvas, _view, frame, feature, _history = scene
    polygon(canvas, frame, feature, "ordinary")
    deleted = Mock()
    window.tools_panel.delete_requested.connect(deleted)
    canvas.set_mode("resize")

    entry = _open_edit_menu(window)["delete"]
    assert entry.text() == "Удалить вершину\tDel" and entry.isEnabled()
    entry.trigger()

    assert len(frame.geometry_v1.points) == 3
    deleted.assert_not_called()
    canvas.set_mode("select")
    assert _open_edit_menu(window)["delete"].text() == "Удалить\tDel"


def test_file_menu_sends_the_requests_of_the_tools_panel(window, tmp_path):
    menu, panel = window._selector_file_menu, window.tools_panel
    names = [action.objectName() for action in menu.actions() if action.objectName()]
    requests = {
        "selectorOpenProjectFileAction": panel.open_project_file_requested,
        "selectorProjectFolderAction": panel.current_project_requested,
        "selectorOpenResultAction": panel.open_result_requested,
        "selectorProgramSettingsAction": panel.settings_requested,
    }
    entries = {action.objectName(): action for action in menu.actions()}
    assert set(requests) <= set(names)
    menu.aboutToShow.emit()
    assert not entries["selectorProjectFolderAction"].isEnabled()  # Nothing is saved yet.

    window.project_state.state = ProjectState(path=str(tmp_path / "Заказы.json"))
    menu.aboutToShow.emit()
    for name, signal in requests.items():
        received = Mock()
        signal.connect(received)
        entries[name].trigger()
        received.assert_called_once_with()

    window.project_state.state = ProjectState(path=str(tmp_path / "Заказы.json"), file_missing=True)
    menu.aboutToShow.emit()
    assert not entries["selectorProjectFolderAction"].isEnabled()


def test_recent_projects_are_read_when_their_menu_opens(window, qtbot, tmp_path):
    menu, opened = window._selector_recent_projects_menu, Mock()
    window.tools_panel.open_project_path_requested.connect(opened)
    menu.aboutToShow.emit()
    assert [action.isEnabled() for action in menu.actions()] == [False]  # "No recent projects"

    saved, moved = tmp_path / "Заказы & смены.json", tmp_path / "moved.json"
    saved.write_text("{}", encoding="utf-8")
    ProjectHistoryStore().record_project(moved)
    ProjectHistoryStore().record_project(saved)
    menu.aboutToShow.emit()

    # A silent drive does not hold the menu: a missing file is marked once the disk answers.
    first, second = menu.actions()
    assert first.text() == "Заказы && смены"
    assert first.isEnabled() and second.isEnabled()
    qtbot.waitUntil(lambda: not second.isEnabled(), timeout=5000)
    assert first.isEnabled()
    assert str(moved) in second.toolTip() and second.toolTip() != str(moved)
    first.trigger()
    opened.assert_called_once_with(str(saved))


def test_an_unreadable_list_of_recent_projects_is_named_in_the_menu(window, monkeypatch):
    monkeypatch.setattr(ProjectHistoryStore, "entries", Mock(side_effect=OSError("disk is gone")))
    window._selector_recent_projects_menu.aboutToShow.emit()
    QApplication.processEvents()
    row, = window._selector_recent_projects_menu.actions()
    assert not row.isEnabled() and row.toolTip() == "disk is gone"
