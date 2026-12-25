from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QUndoStack
from PySide6.QtWidgets import QApplication, QWidget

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


_APP = QApplication.instance() or QApplication([])


def _adapter(
    owner: str,
    *,
    generation: int = 4,
    scope: HistoryScope = HistoryScope.LOCAL,
) -> QUndoStackHistoryAdapter:
    return QUndoStackHistoryAdapter(
        QUndoStack(),
        key=HistoryKey(
            owner_kind="test",
            owner_instance_id=owner,
            project_generation=generation,
            scope=scope,
        ),
        context_label=HistoryText.translated("HistoryContext", owner),
    )


def test_registry_routes_focus_to_nearest_panel_and_falls_back_to_project() -> None:
    shell = QWidget()
    panel = QWidget(shell)
    nested_panel = QWidget(panel)
    editor = QWidget(nested_panel)
    registry = UndoContextRegistry(project_generation=4)
    project = _adapter("project", scope=HistoryScope.PROJECT)
    outer = _adapter("outer")
    inner = _adapter("inner")
    registry.register(project, root_widget=shell)
    registry.register(outer, root_widget=panel)
    registry.register(inner, root_widget=nested_panel)

    assert registry.active_adapter is project
    assert registry.activate_for_widget(editor) is inner
    assert registry.active_adapter is inner
    assert registry.activate_for_widget(panel) is outer
    assert registry.activate_for_widget(shell) is project


def test_registry_rejects_foreign_generation_and_invalidates_old_widgets() -> None:
    registry = UndoContextRegistry(project_generation=4)
    old_panel = QWidget()
    local = _adapter("local")
    registry.register(local, root_widget=old_panel)

    with pytest.raises(ValueError, match="generation"):
        registry.register(_adapter("future", generation=5))

    registry.reset_for_project_generation(5)
    assert registry.keys() == ()
    assert registry.active_adapter is None
    assert not registry.activate(local.key)


def test_destroyed_panel_unregisters_local_adapter_and_restores_project() -> None:
    registry = UndoContextRegistry(project_generation=4)
    shell = QWidget()
    panel = QWidget(shell)
    project = _adapter("project", scope=HistoryScope.PROJECT)
    local = _adapter("local")
    registry.register(project, root_widget=shell)
    registry.register(local, root_widget=panel)
    registry.activate(local.key)

    panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _APP.processEvents()

    assert registry.adapter(local.key) is None
    assert registry.active_adapter is project
