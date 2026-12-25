from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QUndoCommand, QUndoStack
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

import screen_selector.selector.application.undo.undo_router as undo_router_module
from screen_selector.selector.application.undo.history_adapters import (
    QUndoStackHistoryAdapter,
)
from screen_selector.selector.application.undo.history_contracts import (
    HistoryKey,
    HistoryScope,
    HistoryText,
)
from screen_selector.selector.application.undo.undo_context_registry import (
    UndoContextRegistry,
)
from screen_selector.selector.application.undo.undo_router import UndoRouter


_APP = QApplication.instance() or QApplication([])


class _ValueCommand(QUndoCommand):
    def __init__(self, model: dict[str, int], value: int, label: str) -> None:
        super().__init__(label)
        self._model = model
        self._before = model["value"]
        self._after = value

    def redo(self) -> None:
        self._model["value"] = self._after

    def undo(self) -> None:
        self._model["value"] = self._before


def _adapter(
    stack: QUndoStack,
    owner: str,
    *,
    scope: HistoryScope,
) -> QUndoStackHistoryAdapter:
    return QUndoStackHistoryAdapter(
        stack,
        key=HistoryKey(
            owner_kind="test",
            owner_instance_id=owner,
            project_generation=0,
            scope=scope,
        ),
        context_label=HistoryText.translated("HistoryContext", owner),
    )


def test_router_uses_local_history_for_panel_focus_and_project_for_shell() -> None:
    window = QWidget()
    layout = QVBoxLayout(window)
    shell_focus = QWidget(window)
    panel = QWidget(window)
    panel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(shell_focus)
    layout.addWidget(panel)
    project_model = {"value": 0}
    local_model = {"value": 0}
    project_stack = QUndoStack()
    local_stack = QUndoStack()
    project_stack.push(_ValueCommand(project_model, 1, "Проектное действие"))
    local_stack.push(_ValueCommand(local_model, 2, "Локальное действие"))
    registry = UndoContextRegistry(project_generation=0)
    project = _adapter(project_stack, "Проект", scope=HistoryScope.PROJECT)
    local = _adapter(local_stack, "Панель", scope=HistoryScope.LOCAL)
    registry.register(project, root_widget=window)
    registry.register(local, root_widget=panel)
    router = UndoRouter(registry, action_parent=window)
    window.show()

    panel.setFocus()
    _APP.processEvents()
    assert registry.active_adapter is local
    assert "Локальное действие" in router.undo_action.text()
    router.undo_action.trigger()
    assert local_model["value"] == 0
    assert project_model["value"] == 1

    shell_focus.setFocus()
    _APP.processEvents()
    assert registry.active_adapter is project
    router.undo_action.trigger()
    assert project_model["value"] == 0
    window.close()


def test_real_ctrl_z_is_left_to_focused_line_edit_before_local_history() -> None:
    window = QWidget()
    layout = QVBoxLayout(window)
    panel = QWidget(window)
    panel_layout = QVBoxLayout(panel)
    editor = QLineEdit(panel)
    panel_layout.addWidget(editor)
    layout.addWidget(panel)
    local_model = {"value": 0}
    stack = QUndoStack()
    stack.push(_ValueCommand(local_model, 5, "Локальное действие"))
    registry = UndoContextRegistry(project_generation=0)
    local = _adapter(stack, "Панель", scope=HistoryScope.LOCAL)
    registry.register(local, root_widget=panel)
    router = UndoRouter(registry, action_parent=window)
    window.show()
    editor.setFocus()
    QTest.keyClicks(editor, "abc")
    _APP.processEvents()

    assert editor.isUndoAvailable()
    assert not router.undo_action.isEnabled()
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    _APP.processEvents()

    assert editor.text() == ""
    assert local_model["value"] == 5
    assert stack.canUndo()
    window.close()


def test_explicit_local_controls_ignore_native_editor_history() -> None:
    window = QWidget()
    layout = QVBoxLayout(window)
    panel = QWidget(window)
    panel_layout = QVBoxLayout(panel)
    editor = QLineEdit(panel)
    panel_layout.addWidget(editor)
    layout.addWidget(panel)
    local_model = {"value": 0}
    stack = QUndoStack()
    stack.push(_ValueCommand(local_model, 5, "Локальное действие"))
    registry = UndoContextRegistry(project_generation=0)
    local = _adapter(stack, "Панель", scope=HistoryScope.LOCAL)
    registry.register(local, root_widget=panel)
    router = UndoRouter(registry, action_parent=window)
    window.show()
    editor.setFocus()
    QTest.keyClicks(editor, "abc")
    _APP.processEvents()

    assert editor.isUndoAvailable()
    assert router.move_previous(key=local.key).ok
    assert local_model["value"] == 0
    assert editor.text() == "abc"
    window.close()


def test_router_retranslate_uses_stable_context_and_current_history(
    monkeypatch,
) -> None:
    language = {"prefix": "first"}

    def translate(context: str, source: str, *_args) -> str:
        return f"{language['prefix']}:{context}:{source}"

    monkeypatch.setattr(undo_router_module.QCoreApplication, "translate", translate)
    window = QWidget()
    model = {"value": 0}
    stack = QUndoStack()
    stack.push(_ValueCommand(model, 5, "Локальное действие"))
    registry = UndoContextRegistry(project_generation=0)
    local = _adapter(stack, "Панель", scope=HistoryScope.LOCAL)
    registry.register(local, root_widget=window)
    router = UndoRouter(registry, action_parent=window)
    registry.activate(local.key, reason="test")
    router.retranslate_ui()

    assert router.undo_action.text() == (
        "first:UndoRouter:Отменить: first:HistoryEntry:Локальное действие"
    )
    assert router.undo_action.toolTip() == (
        "first:UndoRouter:Отменить «first:HistoryEntry:Локальное действие» · "
        "first:HistoryContext:Панель"
    )

    language["prefix"] = "second"
    router.retranslate_ui()

    assert router.undo_action.text() == (
        "second:UndoRouter:Отменить: second:HistoryEntry:Локальное действие"
    )
    assert router.undo_action.toolTip() == (
        "second:UndoRouter:Отменить «second:HistoryEntry:Локальное действие» · "
        "second:HistoryContext:Панель"
    )
    router.dispose()
    window.close()
