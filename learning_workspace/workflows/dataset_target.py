"""Synchronize the Canvas destination with the workspace's open dataset.

The coordinator owns class choices per dataset for this project session.
Widgets project that choice; imports always read the same validated target.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt

from learning_data import DetectionDraftStore, SegmentationDraftStore
from screen_selector.selector.application.creation_tools import creation_spec_for_mode

from ..dataset_selection_ui import decorate_dataset_choices
from ..dataset_target_bar import CanvasDatasetTargetBar
from ..dataset_wizard import DatasetSourceChoice

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def build_target_bar(workspace: LearningWorkspaceCoordinator) -> None:
    bar = CanvasDatasetTargetBar(workspace._main_window)
    workspace.dataset_target_bar = bar
    workspace._main_window.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)
    bar.dataset_selected.connect(workspace._select_handoff_dataset)
    bar.class_selected.connect(workspace._set_handoff_class)
    bar.choose_class_requested.connect(workspace._edit_handoff_class)
    bar.create_dataset_requested.connect(workspace._create_handoff_dataset)


def selected_class_id(workspace: LearningWorkspaceCoordinator) -> str | None:
    store = workspace._store
    if store is None:
        return None
    selected = workspace._handoff_classes.get(store.draft_id)
    if selected is None:
        if isinstance(store, DetectionDraftStore):
            selected = workspace.detection_canvas.current_class_id
        elif isinstance(store, SegmentationDraftStore):
            selected = workspace.segmentation_canvas.current_class_id
    if selected and any(item.class_id == selected for item in store.list_classes()):
        workspace._handoff_classes[store.draft_id] = selected
        return selected
    # An invalidated choice stays unset until an explicit replacement; do not
    # silently switch subsequent imports to a different class on the next read.
    workspace._handoff_classes[store.draft_id] = ""
    return None


def sync_target(workspace: LearningWorkspaceCoordinator) -> None:
    store = workspace._store
    classes = store.list_classes() if store is not None else ()
    selected = selected_class_id(workspace) or ""
    workspace.dataset_target_bar.set_classes(
        classes, current_class_id=selected, available=store is not None
    )
    workspace.dataset_panel.set_current_class(selected)
    choices = workspace._dataset_choices
    workspace.dataset_target_bar.set_datasets(
        choices, current_path=workspace._current_database_path
    )
    for panel in (
        workspace.classification_panel,
        workspace.detection_panel,
        workspace.segmentation_panel,
    ):
        decorate_dataset_choices(
            panel.dataset_combo, choices, current_path=workspace._current_database_path
        )
    workspace.dataset_target_bar.setEnabled(not workspace._training_data_locked())


def set_handoff_class(workspace: LearningWorkspaceCoordinator, class_id: str) -> None:
    store = workspace._store
    if store is None or workspace._training_data_locked():
        return
    if not any(item.class_id == class_id for item in store.list_classes()):
        return
    workspace._handoff_classes[store.draft_id] = class_id
    sync_target(workspace)


def resolve_class(
    workspace: LearningWorkspaceCoordinator, *, prompt: str
) -> str | None:
    selected = selected_class_id(workspace)
    if selected is not None:
        return selected
    return workspace._choose_quick_handoff_class(prompt=prompt)


def edit_handoff_class(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._training_data_locked():
        return
    workspace._choose_quick_handoff_class(
        prompt=QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "Класс для следующих областей датасета"
        )
    )


def select_handoff_dataset(workspace: LearningWorkspaceCoordinator, path: str) -> None:
    workspace._open_dataset(path, open_canvas_sample=False)
    # Restore the actual open dataset if opening failed or is temporarily locked.
    sync_target(workspace)


def create_handoff_dataset(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._create_dataset(
        fixed_source=DatasetSourceChoice.CANVAS_AREA, defer_canvas_area_import=True
    )


def on_selector_mode_changed(
    workspace: LearningWorkspaceCoordinator, mode: str
) -> None:
    spec = creation_spec_for_mode(mode)
    visible = spec is not None and spec.purpose in {
        "dataset_direct",
        "roi_result_to_dataset",
    }
    workspace.dataset_target_bar.setVisible(visible)
    if visible:
        workspace._ensure_project_scope(open_canvas_sample=False)
        sync_target(workspace)
