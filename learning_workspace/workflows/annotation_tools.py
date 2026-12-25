"""Annotation tools.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction, QActionGroup

from learning_data import DetectionDraftStore, SegmentationDraftStore

from ..detection_canvas import RECTANGLE_TOOL as DETECTION_RECTANGLE_TOOL
from ..detection_canvas import SELECT_TOOL as DETECTION_SELECT_TOOL
from ..display_mode import LearningDisplayMode
from ..segmentation_canvas import (
    BRUSH_ADD_TOOL,
    BRUSH_ERASE_TOOL,
    POLYGON_TOOL,
    PROMPT_BOX_TOOL,
    PROMPT_NEGATIVE_TOOL,
    PROMPT_POSITIVE_TOOL,
)
from ..segmentation_canvas import SELECT_TOOL as SEGMENTATION_SELECT_TOOL

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def build_canvas_annotation_actions(workspace: LearningWorkspaceCoordinator) -> None:
    group = QActionGroup(workspace)
    group.setExclusive(True)
    workspace._canvas_annotation_action_group = group

    def action(name: str, text: str, callback) -> QAction:
        item = QAction(text, workspace._main_window)
        item.setObjectName(name)
        item.setCheckable(True)
        item.triggered.connect(callback)
        group.addAction(item)
        return item

    workspace._detection_select_action = action(
        "learningCanvasDetectionSelectAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Выбрать объект"
        ),
        lambda _checked=False: workspace._arm_detection_tool(DETECTION_SELECT_TOOL),
    )
    workspace._detection_rectangle_action = action(
        "learningCanvasDetectionRectangleAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Прямоугольник"
        ),
        lambda _checked=False: workspace._arm_detection_tool(DETECTION_RECTANGLE_TOOL),
    )
    workspace._segmentation_select_action = action(
        "learningCanvasSegmentationSelectAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Выбрать маску"
        ),
        lambda _checked=False: workspace._arm_segmentation_tool(
            SEGMENTATION_SELECT_TOOL
        ),
    )
    workspace._segmentation_polygon_action = action(
        "learningCanvasSegmentationPolygonAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Полигон маски"
        ),
        lambda _checked=False: workspace._arm_segmentation_tool(POLYGON_TOOL),
    )
    workspace._segmentation_brush_add_action = action(
        "learningCanvasSegmentationBrushAddAction",
        QCoreApplication.translate("LearningWorkspaceCoordinator", "ML · Кисть маски"),
        lambda _checked=False: workspace._arm_segmentation_tool(BRUSH_ADD_TOOL),
    )
    workspace._segmentation_brush_erase_action = action(
        "learningCanvasSegmentationBrushEraseAction",
        QCoreApplication.translate("LearningWorkspaceCoordinator", "ML · Ластик маски"),
        lambda _checked=False: workspace._arm_segmentation_tool(BRUSH_ERASE_TOOL),
    )
    workspace._segmentation_prompt_positive_action = action(
        "learningCanvasSegmentationPromptPositiveAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Точка объекта"
        ),
        lambda _checked=False: workspace._arm_segmentation_tool(PROMPT_POSITIVE_TOOL),
    )
    workspace._segmentation_prompt_negative_action = action(
        "learningCanvasSegmentationPromptNegativeAction",
        QCoreApplication.translate("LearningWorkspaceCoordinator", "ML · Точка фона"),
        lambda _checked=False: workspace._arm_segmentation_tool(PROMPT_NEGATIVE_TOOL),
    )
    workspace._segmentation_prompt_box_action = action(
        "learningCanvasSegmentationPromptBoxAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "ML · Рамка-подсказка"
        ),
        lambda _checked=False: workspace._arm_segmentation_tool(PROMPT_BOX_TOOL),
    )
    workspace._detection_canvas_actions = (
        workspace._detection_select_action,
        workspace._detection_rectangle_action,
    )
    workspace._segmentation_canvas_actions = (
        workspace._segmentation_select_action,
        workspace._segmentation_polygon_action,
        workspace._segmentation_brush_add_action,
        workspace._segmentation_brush_erase_action,
        workspace._segmentation_prompt_positive_action,
        workspace._segmentation_prompt_negative_action,
        workspace._segmentation_prompt_box_action,
    )
    for target, source in (
        (workspace._detection_select_action, "ML · Выбрать объект"),
        (workspace._detection_rectangle_action, "ML · Прямоугольник"),
        (workspace._segmentation_select_action, "ML · Выбрать маску"),
        (workspace._segmentation_polygon_action, "ML · Полигон маски"),
        (workspace._segmentation_brush_add_action, "ML · Кисть маски"),
        (workspace._segmentation_brush_erase_action, "ML · Ластик маски"),
        (workspace._segmentation_prompt_positive_action, "ML · Точка объекта"),
        (workspace._segmentation_prompt_negative_action, "ML · Точка фона"),
        (workspace._segmentation_prompt_box_action, "ML · Рамка-подсказка"),
    ):
        workspace._ui_translations.bind(target, "text", source)
    workspace._canvas_annotation_separator = workspace.workspace_toolbar.addSeparator()
    for item in (
        *workspace._detection_canvas_actions,
        *workspace._segmentation_canvas_actions,
    ):
        workspace.workspace_toolbar.addAction(item)
    workspace._sync_canvas_annotation_actions()


def arm_detection_tool(workspace: LearningWorkspaceCoordinator, tool: str) -> None:
    if tool != DETECTION_SELECT_TOOL and not workspace._mode_action_available("annotation.manual", task_ref=workspace.training_panel.training_task_ref):
        return
    if workspace._training_data_locked() or not isinstance(
        workspace._store, DetectionDraftStore
    ):
        return
    if not workspace._active:
        workspace.activate()
    workspace.detection_canvas.set_tool(tool)
    workspace._clear_selector_tool_display()
    workspace._sync_canvas_annotation_actions()


def arm_segmentation_tool(workspace: LearningWorkspaceCoordinator, tool: str) -> None:
    if tool != SEGMENTATION_SELECT_TOOL and not workspace._mode_action_available("annotation.manual", task_ref=workspace.training_panel.training_task_ref):
        return
    if workspace._training_data_locked() or not isinstance(
        workspace._store, SegmentationDraftStore
    ):
        return
    if not workspace._active:
        workspace.activate()
    workspace.segmentation_canvas.set_tool(tool)
    workspace._clear_selector_tool_display()
    workspace._sync_canvas_annotation_actions()


def clear_selector_tool_display(workspace: LearningWorkspaceCoordinator) -> None:
    tools_panel = getattr(workspace._main_window, "tools_panel", None)
    if tools_panel is not None:
        tools_panel.set_current_mode_display("")


def training_data_locked(workspace: LearningWorkspaceCoordinator) -> bool:
    controller = workspace._training_controller
    return controller is not None and controller.is_running


def sync_canvas_annotation_actions(workspace: LearningWorkspaceCoordinator) -> None:
    editable = not workspace._training_data_locked()
    if hasattr(workspace, "_program_mode_context"):
        try:
            workspace._require_mode_action("annotation.manual", task_ref=workspace.training_panel.training_task_ref)
        except ValueError:
            editable = False
    workspace.dataset_target_bar.setEnabled(editable)
    advanced = workspace._display_mode is LearningDisplayMode.ADVANCED
    detection_visible = advanced and isinstance(workspace._store, DetectionDraftStore)
    segmentation_visible = advanced and isinstance(
        workspace._store,
        SegmentationDraftStore,
    )
    for item in getattr(workspace, "_detection_canvas_actions", ()):
        item.setVisible(detection_visible)
        item.setEnabled(editable or (item is workspace._detection_select_action and isinstance(workspace._store, DetectionDraftStore)))
    for item in getattr(workspace, "_segmentation_canvas_actions", ()):
        item.setVisible(segmentation_visible)
        item.setEnabled(editable or (item is workspace._segmentation_select_action and isinstance(workspace._store, SegmentationDraftStore)))
    separator = getattr(workspace, "_canvas_annotation_separator", None)
    if separator is not None:
        separator.setVisible(detection_visible or segmentation_visible)
    has_store = workspace._store is not None and editable
    add_data_button = getattr(workspace, "add_data_button", None)
    if add_data_button is not None:
        add_data_button.setEnabled(has_store)
        add_data_button.setToolTip(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Выберите источник изображений для текущего датасета.",
            )
            if has_store
            else QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сначала создайте или выберите датасет.",
            )
        )
        if not editable:
            add_data_button.setToolTip(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Дождитесь завершения текущей операции.",
                )
            )

    handler = workspace._canvas_controller.document_tool_handler
    checked = None
    if handler is workspace.detection_canvas:
        checked = {
            DETECTION_SELECT_TOOL: workspace._detection_select_action,
            DETECTION_RECTANGLE_TOOL: workspace._detection_rectangle_action,
        }.get(workspace.detection_canvas.tool)
    elif handler is workspace.segmentation_canvas:
        checked = {
            SEGMENTATION_SELECT_TOOL: workspace._segmentation_select_action,
            POLYGON_TOOL: workspace._segmentation_polygon_action,
            BRUSH_ADD_TOOL: workspace._segmentation_brush_add_action,
            BRUSH_ERASE_TOOL: workspace._segmentation_brush_erase_action,
            PROMPT_POSITIVE_TOOL: workspace._segmentation_prompt_positive_action,
            PROMPT_NEGATIVE_TOOL: workspace._segmentation_prompt_negative_action,
            PROMPT_BOX_TOOL: workspace._segmentation_prompt_box_action,
        }.get(workspace.segmentation_canvas.tool)
    group = getattr(workspace, "_canvas_annotation_action_group", None)
    if group is None:
        return
    group.setExclusive(False)
    for item in group.actions():
        item.setChecked(item is checked)
    group.setExclusive(True)
