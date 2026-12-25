"""Training preview.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from learning_data import (
    CLASSIFICATION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    DetectionDraftStore,
    SegmentationDraftStore,
    decode_instance_mask_transport,
)

from ..segmentation_canvas import binary_mask_to_painter_path
from ..training_preview_canvas import TrainingPreviewCanvasController

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def on_preprocessing_preview_ready(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        workspace._cancel_training()
        workspace._show_operation_failure("Training preview result is invalid")
        return
    if workspace._store is None:
        workspace._cancel_training()
        workspace._show_operation_failure("Training preview dataset is unavailable")
        return
    if not workspace._active:
        workspace._pending_preprocessing_preview = (payload, 0)
        return
    if workspace._preprocessing_preview_result is None:
        workspace._preprocessing_preview_return_sample_id = (
            workspace.canvas_adapter.current_sample_id
        )
        workspace._unregister_history()
        if isinstance(workspace._store, DetectionDraftStore):
            workspace.detection_canvas.deactivate()
        elif isinstance(workspace._store, SegmentationDraftStore):
            workspace.segmentation_canvas.deactivate()
    workspace._preprocessing_preview_result = payload
    workspace._preprocessing_preview_index = 0
    try:
        workspace._show_preprocessing_preview(0)
    except Exception as error:
        logger.exception("Training input preview could not be shown on Canvas")
        workspace._cancel_training()
        workspace._show_operation_failure(str(error))


def show_preprocessing_preview(
    workspace: LearningWorkspaceCoordinator, index: int
) -> None:
    payload = workspace._preprocessing_preview_result
    store = workspace._store
    if payload is None or store is None:
        return
    items = payload["items"]
    item = items[index]
    classes = {definition.class_id: definition for definition in store.list_classes()}

    def overlay(annotation_items, title: str, *, masks: bool) -> dict[str, object]:
        detections = []
        mask_paths = []
        for annotation_item in annotation_items:
            class_id = str(annotation_item["class_id"])
            definition = classes[class_id]
            if masks:
                origin_x, origin_y, mask = decode_instance_mask_transport(
                    annotation_item["mask"]
                )
                mask_paths.append(
                    {
                        "path": binary_mask_to_painter_path(
                            mask,
                            origin_x=origin_x,
                            origin_y=origin_y,
                        ),
                        "label": definition.name,
                        "color": definition.color,
                    }
                )
            else:
                detections.append(
                    {
                        "bbox": dict(annotation_item["bbox"]),
                        "label": definition.name,
                        "color": definition.color,
                    }
                )
        return {
            "classification": {
                "text": title,
                "above_threshold": True,
            },
            "detections": detections,
            "masks": mask_paths,
        }

    augmentation = bool(payload.get("augmentation_enabled"))
    source_title = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "БЕЗ АУГМЕНТАЦИИ · вход модели",
    )
    if augmentation:
        transformed_title = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "С АУГМЕНТАЦИЕЙ · вход модели",
        )
    else:
        transformed_title = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "АУГМЕНТАЦИИ ВЫКЛЮЧЕНЫ · тот же вход модели",
        )
    if payload["task_ref"] == CLASSIFICATION_TASK_REF:
        class_name = classes[str(item["class_id"])].name
        source_title = f"{source_title} · {class_name}"
        transformed_title = f"{transformed_title} · {class_name}"
    segmentation = payload["task_ref"] == INSTANCE_SEGMENTATION_TASK_REF
    source_annotations = item["source_masks"] if segmentation else item["source_boxes"]
    transformed_annotations = (
        item["transformed_masks"] if segmentation else item["transformed_boxes"]
    )

    canvas = workspace._ensure_training_preview_canvas()
    canvas.show(
        item,
        preview_seed=int(payload["preview_seed"]),
        experiment_digest=str(payload["experiment_spec_digest"]),
        source_overlay=overlay(
            source_annotations,
            source_title,
            masks=segmentation,
        ),
        transformed_overlay=overlay(
            transformed_annotations,
            transformed_title,
            masks=segmentation,
        ),
    )
    operation_names = {
        "random_resized_crop": "random crop + resize",
        "color_jitter": QCoreApplication.translate("LearningMessages", "яркость/контраст"),
        "horizontal_flip": QCoreApplication.translate(
            "LearningMessages",
            "горизонтальное отражение",
        ),
    }
    operations = tuple(
        operation_names.get(str(value.get("kind")), str(value.get("kind")))
        for value in payload.get("operations", ())
        if isinstance(value, dict)
    )
    operations_text = ", ".join(operations) if operations else QCoreApplication.translate(
        "LearningMessages",
        "без аугментаций",
    )
    flip_text = (
        QCoreApplication.translate("LearningMessages", " · отражение применено") if bool(item.get("horizontally_flipped")) else ""
    )
    size = tuple(int(value) for value in item["display_size"])
    summary = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Один воспроизводимый вариант · seed {seed} · {operations}{flip} · вход {width}×{height} · TorchVision {backend}. Нормализация отменена только для экрана.",
    ).format(
        seed=int(payload["preview_seed"]),
        operations=operations_text,
        flip=flip_text,
        width=size[0],
        height=size[1],
        backend=str(payload["backend_version"]),
    )
    workspace._preprocessing_preview_index = index
    workspace.training_panel.set_preprocessing_preview(
        position=index + 1,
        total=len(items),
        sample_id=str(item["sample_id"]),
        summary=summary,
    )
    workspace._update_context_label()


def ensure_training_preview_canvas(
    workspace: LearningWorkspaceCoordinator,
) -> TrainingPreviewCanvasController:
    controller = workspace._training_preview_canvas
    if controller is not None:
        return controller
    presentations = workspace._main_window.canvas_presentation_controller
    controller = TrainingPreviewCanvasController(
        canvas_controller=workspace._canvas_controller,
        workspace=workspace._canvas_workspace,
        presentation_controller=presentations,
        canvas_adapter=workspace.canvas_adapter,
        parent=workspace,
    )
    workspace._training_preview_canvas = controller
    return controller


def show_previous_preprocessing_preview(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if workspace._preprocessing_preview_index > 0:
        workspace._show_preprocessing_preview(
            workspace._preprocessing_preview_index - 1
        )


def show_next_preprocessing_preview(workspace: LearningWorkspaceCoordinator) -> None:
    payload = workspace._preprocessing_preview_result
    if payload is not None and workspace._preprocessing_preview_index + 1 < len(
        payload["items"]
    ):
        workspace._show_preprocessing_preview(
            workspace._preprocessing_preview_index + 1
        )


def refresh_preprocessing_preview(workspace: LearningWorkspaceCoordinator) -> None:
    controller = workspace._training_controller
    if controller is None:
        return
    try:
        workspace.training_panel.set_preprocessing_preview_busy(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Строим другой воспроизводимый вариант тем же pipeline…",
            )
        )
        controller.refresh_preprocessing_preview()
    except Exception as error:
        workspace._show_operation_failure(str(error))


def continue_training(workspace: LearningWorkspaceCoordinator) -> None:
    controller = workspace._training_controller
    if controller is None:
        return
    try:
        workspace._close_preprocessing_preview()
        workspace.training_panel.set_preprocessing_preview_busy(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Предпросмотр подтверждён. Запускаем обучение…",
            )
        )
        controller.continue_training()
    except Exception as error:
        logger.exception("Training confirmation failed")
        workspace._show_operation_failure(str(error))


def resume_training(workspace: LearningWorkspaceCoordinator) -> None:
    controller = workspace._training_controller
    if controller is None:
        return
    try:
        controller.resume_interrupted()
    except Exception as error:
        logger.exception("Interrupted training could not be resumed")
        workspace._show_operation_failure(str(error))


def on_training_resume_available(
    workspace: LearningWorkspaceCoordinator, run: object
) -> None:
    workspace.training_panel.set_interrupted_run(run)


def close_preprocessing_preview(
    workspace: LearningWorkspaceCoordinator, *, restore_sample: bool = True
) -> None:
    had_preview = workspace._preprocessing_preview_result is not None
    return_sample_id = workspace._preprocessing_preview_return_sample_id
    workspace._preprocessing_preview_result = None
    workspace._preprocessing_preview_index = -1
    workspace._preprocessing_preview_return_sample_id = ""
    if workspace._training_preview_canvas is not None:
        workspace._training_preview_canvas.close()
    workspace.training_panel.clear_preprocessing_preview()
    if (
        not had_preview
        or not restore_sample
        or not workspace._active
        or workspace._store is None
    ):
        workspace._update_context_label()
        return
    if not workspace._training_data_locked() and isinstance(
        workspace._store, DetectionDraftStore
    ):
        workspace.detection_canvas.activate()
    elif not workspace._training_data_locked() and isinstance(
        workspace._store, SegmentationDraftStore
    ):
        workspace.segmentation_canvas.activate()
    if return_sample_id:
        workspace._open_sample(return_sample_id)
    else:
        workspace._open_latest_dataset_sample_if_available()
    workspace._register_history()
    workspace._update_context_label()
