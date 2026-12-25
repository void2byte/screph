"""History.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QWidget

from learning_data import DetectionDraftStore, SegmentationDraftStore
from screen_selector.selector.application.undo import (
    HistoryKey,
    HistoryText,
    QUndoStackHistoryAdapter,
)
from screph_process.messages import translate

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def job_context_revision(workspace: LearningWorkspaceCoordinator) -> str:
    revision = workspace._store.revision if workspace._store is not None else 0
    return f"{workspace._scope_identity}|{workspace._current_database_path}|{revision}"


def register_history(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._unregister_history()
    if workspace._training_data_locked():
        return
    registry = getattr(workspace._main_window, "undo_context_registry", None)
    if registry is None or workspace._store is None:
        return
    if isinstance(workspace._store, DetectionDraftStore):
        stack = workspace.detection_canvas.undo_stack
        owner_kind = "learning.detection"
        sample_id = workspace.detection_canvas.current_sample_id
        if stack is None or not sample_id:
            return
        fingerprint = f"{workspace._current_database_path}|{sample_id}"
    elif isinstance(workspace._store, SegmentationDraftStore):
        stack = workspace.segmentation_canvas.undo_stack
        owner_kind = "learning.segmentation"
        sample_id = workspace.segmentation_canvas.current_sample_id
        if stack is None or not sample_id:
            return
        fingerprint = f"{workspace._current_database_path}|{sample_id}"
    else:
        stack = workspace.classification_panel.undo_stack
        owner_kind = "learning.classification"
        fingerprint = workspace._current_database_path
    adapter = QUndoStackHistoryAdapter(
        stack,
        key=HistoryKey(
            owner_kind=owner_kind,
            owner_instance_id=workspace._store.draft_id,
            project_generation=registry.project_generation,
            context_fingerprint=fingerprint,
        ),
        context_label=HistoryText.translated(
            "MainWindow",
            translate("LearningMessages", "Разметка · {dataset}"),
            dataset=workspace._store.summary().name,
        ),
    )
    registry.register(adapter, root_widget=workspace.dataset_panel)
    workspace._history_adapter = adapter


def unregister_history(workspace: LearningWorkspaceCoordinator) -> None:
    adapter = workspace._history_adapter
    workspace._history_adapter = None
    if adapter is None:
        return
    registry = getattr(workspace._main_window, "undo_context_registry", None)
    if registry is not None:
        registry.unregister(adapter.key)
    adapter.dispose()


def activate_learning_history(
    workspace: LearningWorkspaceCoordinator, *, reason: str
) -> None:
    adapter = workspace._history_adapter
    registry = getattr(workspace._main_window, "undo_context_registry", None)
    if adapter is not None and registry is not None:
        registry.activate(adapter.key, reason=reason)


def on_focus_changed(workspace: LearningWorkspaceCoordinator, _old, current) -> None:
    if not workspace._active or not isinstance(current, QWidget):
        return
    if any(
        workspace._is_descendant(current, root)
        for root in (
            workspace.dataset_panel,
            workspace.training_panel,
        )
    ):
        workspace._activate_learning_history(reason="learning-focus")


def on_document_tool_handler_changed(
    workspace: LearningWorkspaceCoordinator, handler: object | None
) -> None:
    workspace._sync_canvas_annotation_actions()
    if not workspace._active:
        return
    if (
        handler is workspace.detection_canvas
        or handler is workspace.segmentation_canvas
    ):
        workspace._clear_selector_tool_display()
        workspace._activate_learning_history(reason="learning-canvas-tool")
        return
    if handler is None and workspace._training_data_locked():
        # Suspending ML annotation for freeze/preview is not a user switch
        # to Selector. Explicit Selector tool selection still deactivates us.
        return
    # Selector tools own the complete project document.  Leaving the ML
    # handler must restore the pre-Learning source and its full object set.
    workspace.deactivate()
    registry = getattr(workspace._main_window, "undo_context_registry", None)
    if registry is not None:
        registry.activate_project(reason="selector-canvas-tool")


def on_selector_tool_selected(
    workspace: LearningWorkspaceCoordinator, _mode: str
) -> None:
    if workspace._active:
        workspace.deactivate()


def on_learning_canvas_tool_changed(
    workspace: LearningWorkspaceCoordinator, _tool: str
) -> None:
    workspace._clear_selector_tool_display()
    workspace._sync_canvas_annotation_actions()
    if workspace._active:
        workspace._activate_learning_history(reason="learning-canvas-tool-changed")


def on_document_gesture_started(
    workspace: LearningWorkspaceCoordinator, recipient: object | None
) -> None:
    if not workspace._active:
        return
    if (
        recipient is workspace.detection_canvas
        or recipient is workspace.segmentation_canvas
    ):
        workspace._activate_learning_history(reason="learning-canvas-gesture")
        return
    registry = getattr(workspace._main_window, "undo_context_registry", None)
    if registry is not None:
        registry.activate_project(reason="selector-canvas-gesture")


def is_descendant(widget: QWidget, root: QWidget) -> bool:
    current: QWidget | None = widget
    while current is not None:
        if current is root:
            return True
        current = current.parentWidget()
    return False
