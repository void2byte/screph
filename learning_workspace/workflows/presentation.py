"""Presentation.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QTimer, Qt

from learning_data import DetectionDraftStore, SegmentationDraftStore

from ..classification_panel import ClassificationDatasetPanel
from ..detection_panel import DetectionDatasetPanel
from ..display_mode import LearningDisplayMode, learning_display_mode
from ..segmentation_panel import SegmentationDatasetPanel

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def on_display_mode_changed(
    workspace: LearningWorkspaceCoordinator, index: int
) -> None:
    if index < 0:
        return
    workspace._set_display_mode(
        learning_display_mode(workspace.display_mode_combo.itemData(index))
    )


def set_display_mode(
    workspace: LearningWorkspaceCoordinator,
    mode: LearningDisplayMode | str,
    *,
    persist: bool = True,
) -> None:
    resolved = learning_display_mode(mode)
    workspace._display_mode = resolved
    combo_index = workspace.display_mode_combo.findData(resolved.value)
    workspace.display_mode_combo.blockSignals(True)
    workspace.display_mode_combo.setCurrentIndex(combo_index)
    workspace.display_mode_combo.blockSignals(False)
    for panel in (
        workspace.classification_panel,
        workspace.detection_panel,
        workspace.segmentation_panel,
        workspace.training_panel,
    ):
        panel.set_display_mode(resolved)
    advanced = resolved is LearningDisplayMode.ADVANCED
    for action in (
        workspace.import_files_action,
        workspace.selector_import_action,
        workspace.import_folder_action,
        workspace.capture_import_action,
        workspace.project_snapshot_action,
        workspace.demo_training_suite_action,
    ):
        action.setVisible(advanced)
    workspace.demo_separator.setVisible(advanced)
    workspace.add_data_toolbar_action.setVisible(not advanced)
    workspace.more_actions_toolbar_action.setVisible(True)
    workspace.project_snapshot_menu_action.setVisible(not advanced)
    workspace._sync_canvas_annotation_actions()
    workspace._update_context_label()
    if hasattr(workspace, "_program_mode_context"):
        workspace.refresh_program_mode_context()
    if persist and workspace._settings_manager is not None:
        workspace._settings_manager.set_setting(
            _DISPLAY_MODE_SETTING,
            resolved.value,
        )


def focus_dataset_next_step(workspace: LearningWorkspaceCoordinator) -> None:
    panel = workspace.dataset_panel
    if isinstance(panel, ClassificationDatasetPanel):
        summary = workspace._store.summary() if workspace._store is not None else None
        if summary is not None and summary.unlabeled_sample_count:
            panel.select_next_unlabeled()
    elif isinstance(panel, DetectionDatasetPanel):
        panel.select_next_unannotated()
    elif isinstance(panel, SegmentationDatasetPanel):
        panel.select_next_unannotated()
    workspace.dataset_scroll.ensureWidgetVisible(panel.sample_view)
    panel.sample_view.setFocus(Qt.FocusReason.ShortcutFocusReason)


def ensure_learning_viewport(workspace: LearningWorkspaceCoordinator) -> None:
    """Give the first Learning visit usable space without locking the dock."""

    if (
        workspace._learning_viewport_initialized
        or not workspace.learning_page.isVisible()
    ):
        return
    dock = workspace._main_window.capture_dock
    workspace._learning_viewport_initialized = True
    if dock.isFloating():
        return
    # The shared Capture tabs deliberately ignore page height hints. Request
    # Learning's working minimum once, retaining room for the same Canvas.
    chrome_height = (
        workspace._main_window.capture_tabs.tabBar().sizeHint().height()
        + dock.fontMetrics().lineSpacing()
    )
    requested_height = max(
        workspace.learning_page.minimumSizeHint().height() + chrome_height,
        workspace._main_window.contentsRect().height() * 3 // 5,
    )
    if dock.height() < requested_height:
        previous_height = dock.height()
        workspace._main_window.resizeDocks(
            [dock], [requested_height], Qt.Orientation.Vertical
        )
        # The room is taken from the Canvas for this tab only; leaving the
        # tab gives it back (release_learning_viewport). Qt may apply the
        # height on the next layout turn and clamp it, so the height actually
        # given is read then.
        workspace._learning_viewport_grant = (previous_height, requested_height)

        def remember_given_height() -> None:
            grant = workspace._learning_viewport_grant
            if grant is not None and grant[0] == previous_height and workspace.learning_page.isVisible():
                workspace._learning_viewport_grant = (previous_height, dock.height())

        QTimer.singleShot(0, workspace, remember_given_height)


# A separator drag of a pixel or two is not a height the user chose.
_GRANT_TOLERANCE = 2


def release_learning_viewport(workspace: LearningWorkspaceCoordinator) -> None:
    """Give the Canvas back the room taken for Learning when its tab is left.

    Before this, the first Learning visit enlarged the lower panel to three
    fifths of the window and every other tab kept that height: the Capture
    tab showed an empty panel over a Canvas of half its former height. Only
    the automatic height is undone. A height the user set by the separator
    while in Learning stays, and Learning then keeps it on later visits.
    """

    grant = workspace._learning_viewport_grant
    workspace._learning_viewport_grant = None
    if grant is None:
        return
    previous_height, given_height = grant
    dock = workspace._main_window.capture_dock
    if dock.isFloating() or dock.isHidden():
        return
    if abs(dock.height() - given_height) > _GRANT_TOLERANCE:
        return
    # The next visit asks for its working height again.
    workspace._learning_viewport_initialized = False
    workspace._main_window.resizeDocks(
        [dock], [previous_height], Qt.Orientation.Vertical
    )


def select_learning_tab(workspace: LearningWorkspaceCoordinator) -> None:
    capture_tabs = workspace._main_window.capture_tabs
    learning_index = capture_tabs.indexOf(workspace.learning_page)
    if learning_index < 0:
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "The Learning tab was removed from 'Работа с изображениями'",
        ))
    workspace._main_window.capture_dock.show()
    if capture_tabs.currentIndex() == learning_index:
        return
    workspace._selecting_learning_tab = True
    try:
        capture_tabs.setCurrentIndex(learning_index)
    finally:
        workspace._selecting_learning_tab = False


def on_capture_tab_changed(workspace: LearningWorkspaceCoordinator, index: int) -> None:
    if workspace._selecting_learning_tab:
        return
    capture_tabs = workspace._main_window.capture_tabs
    learning_selected = capture_tabs.widget(index) is workspace.learning_page
    if not learning_selected:
        release_learning_viewport(workspace)
        if workspace._active:
            workspace.deactivate()
        return
    if workspace._active:
        return
    try:
        workspace.activate()
    except Exception as error:
        logger.exception("Learning workspace activation failed")
        workspace._show_operation_failure(str(error))


def update_context_label(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._store is None:
        dataset = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "датасет не выбран",
        )
        revision = "—"
    else:
        summary = workspace._store.summary()
        dataset = summary.name
        lineage = workspace._store.correction_lineage()
        if lineage is not None:
            dataset = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "{name} · исправление {count} ошибок",
            ).format(
                name=dataset,
                count=len(lineage.correction_sample_ids),
            )
        revision = str(summary.revision)
    if isinstance(workspace._store, DetectionDraftStore):
        task = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "поиск объектов",
        )
    elif isinstance(workspace._store, SegmentationDraftStore):
        task = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "сегментация объектов",
        )
    else:
        task = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "классификация",
        )
    if workspace._display_mode is LearningDisplayMode.SIMPLE:
        if workspace._store is None:
            workspace.context_label.setText(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Датасет не выбран",
                )
            )
        else:
            workspace.context_label.setText(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "{dataset} · {task} · {count} изображений",
                ).format(
                    dataset=dataset,
                    task=task,
                    count=workspace._store.summary().sample_count,
                )
            )
        return
    if workspace._preprocessing_preview_result is not None:
        sample = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "предпросмотр входа модели",
        )
    elif workspace._inference_result is not None:
        sample = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "предпросмотр модели",
        )
    else:
        sample = workspace.canvas_adapter.current_sample_id or "—"
    workspace.context_label.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Learning · {dataset} · {sample} · {task} · draft r{revision}",
        ).format(dataset=dataset, sample=sample, task=task, revision=revision)
    )


_DISPLAY_MODE_SETTING = "learning.workspace.display_mode"
