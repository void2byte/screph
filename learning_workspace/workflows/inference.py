"""Inference.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    DetectionDraftStore,
    SegmentationDraftStore,
    decode_instance_mask_transport,
)
from training_experiments import PromotedModel
from training_experiments.inference_worker import (
    INFERENCE_RESULT_FORMAT,
    INFERENCE_SPEC_FORMAT,
    MAX_PREVIEW_IMAGES,
)
from training_experiments.result_publication import TrainingRunResult

from ..folder_import import supported_image_extensions
from ..ml_process_jobs import MlProcessOperation
from ..segmentation_canvas import binary_mask_to_painter_path

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")

from .datasets import _LEARNING_COLORS


def open_image_model_runtime(
    workspace: LearningWorkspaceCoordinator, model: object
) -> None:
    if (
        not isinstance(model, (PromotedModel, TrainingRunResult))
        or not workspace._active
        or workspace._artifacts is None
    ):
        workspace._show_operation_failure("Image model Runtime handoff is unavailable")
        return
    try:
        python_command = tuple(
            workspace._runtime_dependency_service.python_command_for_component(
                "ml.runtime"
            )
        )
        if len(python_command) != 1:
            raise RuntimeError("ML runtime must provide exactly one Python executable")
        project_id, project_revision = workspace._exact_runtime_project_identity()
        from runtime.ml.model_target import (
            build_image_model_runtime_ref,
            image_model_runtime_configuration,
        )

        if isinstance(model, PromotedModel):
            manifest_ref = model.manifest_ref
            manifest_digest = model.manifest_digest
            model_id = model.model_id
            task_ref = model.task_ref
            display_name = model.name
        else:
            manifest_ref = model.candidate_manifest_ref
            manifest_digest = model.candidate_manifest_digest
            model_id = model.run_id
            task_ref = None
            display_name = model.run_id

        runtime_ref = build_image_model_runtime_ref(
            artifact_root=workspace._artifacts.root_dir,
            model_manifest_ref=manifest_ref,
            model_manifest_digest=manifest_digest,
            model_id=model_id,
            task_ref=task_ref,
            project_id=project_id,
            project_revision=project_revision,
        )
        configuration = image_model_runtime_configuration(
            runtime_ref,
            device=workspace.training_panel.model_runtime_device,
            confidence_threshold=workspace.training_panel.inference_threshold,
        )
        from learning_workspace.model_runtime_launcher import (
            open_image_model_run_inspection,
        )

        window = open_image_model_run_inspection(
            runtime_ref=runtime_ref,
            configuration=configuration,
            python_executable=python_command[0],
            main_window=workspace._main_window,
            parent=workspace._main_window,
        )
    except Exception as error:
        logger.exception("Image model Runtime handoff failed")
        workspace._show_operation_failure(str(error))
        return
    if window is None:
        return
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Модель {name} готова к проверке",
        ).format(name=display_name),
        10000,
    )


def request_inference_preview(
    workspace: LearningWorkspaceCoordinator, model: PromotedModel
) -> None:
    if (
        not isinstance(model, PromotedModel)
        or not workspace._active
        or workspace._artifacts is None
        or workspace._store is None
        or workspace._job_controller.is_running
    ):
        return
    if model.task_ref != workspace._store.summary().task_ref:
        workspace._show_operation_failure(
            "Selected model belongs to a different image-learning task"
        )
        return
    patterns = " ".join(f"*{suffix}" for suffix in supported_image_extensions())
    image_filter = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Изображения ({patterns});;Все файлы (*)",
    ).format(patterns=patterns)
    files, _selected_filter = QFileDialog.getOpenFileNames(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Новые изображения для проверки модели",
        ),
        "",
        image_filter,
    )
    if not files:
        return
    if len(files) > MAX_PREVIEW_IMAGES:
        notifications.information(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Слишком много изображений",
            ),
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "За один предпросмотр можно проверить не более {count} изображений.",
            ).format(count=MAX_PREVIEW_IMAGES),
        )
        return
    try:
        command = tuple(
            workspace._runtime_dependency_service.python_command_for_component(
                "ml.runtime"
            )
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        spec = {
            "format": INFERENCE_SPEC_FORMAT,
            "artifact_root": str(workspace._artifacts.root_dir),
            "model_manifest_ref": model.manifest_ref,
            "model_manifest_digest": model.manifest_digest,
            "image_paths": [
                str(Path(path).expanduser().resolve(strict=True)) for path in files
            ],
            "device": workspace.training_panel.inference_device,
        }
        workspace._job_kind = "inference-preview"
        workspace.dataset_panel.setEnabled(False)
        workspace.training_panel.set_inference_busy(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Запускаем модель в локальном ML-процессе…",
            )
        )
        operation = MlProcessOperation()
        job = workspace._inference_preview_job
        workspace._job_controller.start(
            "learning.model.inference_preview",
            lambda request, token: operation.execute(
                request, token,
                lambda: job(command, spec, token, operation),
            ),
            context_revision=workspace._job_context_revision(),
            resource=operation,
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.dataset_panel.setEnabled(True)
        workspace.training_panel.clear_inference_preview()
        workspace._show_operation_failure(str(error))


def inference_preview_job(command, spec, token, operation: MlProcessOperation, *, post_cleanup=None):
    return operation.run_json(
        command, "inference", "training_experiments.inference_worker", token,
        build_spec=lambda _root: spec,
        temp_prefix="screph-inference-preview-", timeout_seconds=300,
        activate=True, max_result_bytes=32 * 1024 * 1024,
        post_cleanup=(None if post_cleanup is None else lambda payload, _root: post_cleanup(payload)),
    )


def enter_inference_preview(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    if not workspace._active or workspace._store is None:
        raise RuntimeError("Learning must be active to show model predictions")
    if (
        not isinstance(payload, dict)
        or payload.get("format") != INFERENCE_RESULT_FORMAT
        or payload.get("purpose") != "interactive_preview_not_evaluation"
        or payload.get("task_ref") != workspace._store.summary().task_ref
    ):
        raise RuntimeError("Inference worker result does not match this dataset")
    results = payload.get("results")
    if (
        not isinstance(results, list)
        or not 1 <= len(results) <= MAX_PREVIEW_IMAGES
        or not all(isinstance(item, dict) for item in results)
    ):
        raise RuntimeError("Inference worker returned an invalid image list")

    workspace._inference_return_sample_id = workspace.canvas_adapter.current_sample_id
    workspace._inference_result = payload
    workspace._inference_index = 0
    workspace._unregister_history()
    if isinstance(workspace._store, DetectionDraftStore):
        workspace.detection_canvas.deactivate()
    elif isinstance(workspace._store, SegmentationDraftStore):
        workspace.segmentation_canvas.deactivate()
    workspace.dataset_panel.setEnabled(False)
    workspace._show_inference_result(0, open_image=True)


def show_inference_result(
    workspace: LearningWorkspaceCoordinator, index: int, *, open_image: bool
) -> None:
    payload = workspace._inference_result
    if payload is None:
        return
    results = payload["results"]
    result = results[index]
    if open_image:
        workspace.canvas_adapter.open_preview_image(str(result["image_path"]))
    threshold = workspace.training_panel.inference_threshold
    predictions = result["predictions"]
    task_ref = str(payload["task_ref"])
    device = str(payload["device"]).upper()
    latency = float(result["latency_ms"])

    if task_ref == CLASSIFICATION_TASK_REF:
        top = predictions[0]
        confidence = float(top["confidence"])
        above_threshold = confidence >= threshold
        class_name = str(top["class_name"])
        classification_text = (
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "ПРЕДПРОСМОТР · {class_name} · {confidence:.1%}",
            ).format(class_name=class_name, confidence=confidence)
            if above_threshold
            else QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "ПРЕДПРОСМОТР · ниже порога · {class_name} {confidence:.1%}",
            ).format(class_name=class_name, confidence=confidence)
        )
        overlay = {
            "classification": {
                "text": classification_text,
                "above_threshold": above_threshold,
            },
            "detections": [],
            "masks": [],
        }
        top_summary = " · ".join(
            f"{item['class_name']} {float(item['confidence']):.1%}"
            for item in predictions
        )
        summary = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Топ-классы: {classes}. Порог {threshold:.0%} · {latency:.0f} мс · {device}. Это не оценка качества.",
        ).format(
            classes=top_summary,
            threshold=threshold,
            latency=latency,
            device=device,
        )
    elif task_ref == DETECTION_TASK_REF:
        visible_predictions = tuple(
            item for item in predictions if float(item["confidence"]) >= threshold
        )
        detections = []
        for item in visible_predictions:
            class_id = str(item["class_id"])
            color_index = hashlib.sha256(class_id.encode("utf-8")).digest()[0] % len(
                _LEARNING_COLORS
            )
            detections.append(
                {
                    "bbox": dict(item["bbox"]),
                    "label": f"{item['class_name']} · {float(item['confidence']):.1%}",
                    "color": _LEARNING_COLORS[color_index],
                }
            )
        overlay = {
            "classification": None,
            "detections": detections,
            "masks": [],
        }
        summary = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Показано объектов: {visible} из {total}. Порог {threshold:.0%} · {latency:.0f} мс · {device}. Это не оценка качества.",
        ).format(
            visible=len(visible_predictions),
            total=len(predictions),
            threshold=threshold,
            latency=latency,
            device=device,
        )
    elif task_ref == INSTANCE_SEGMENTATION_TASK_REF:
        visible_predictions = tuple(
            item for item in predictions if float(item["confidence"]) >= threshold
        )
        masks = []
        for item in visible_predictions:
            class_id = str(item["class_id"])
            color_index = hashlib.sha256(class_id.encode("utf-8")).digest()[0] % len(
                _LEARNING_COLORS
            )
            origin_x, origin_y, mask = decode_instance_mask_transport(item["mask"])
            masks.append(
                {
                    "path": binary_mask_to_painter_path(
                        mask,
                        origin_x=origin_x,
                        origin_y=origin_y,
                    ),
                    "label": f"{item['class_name']} · {float(item['confidence']):.1%}",
                    "color": _LEARNING_COLORS[color_index],
                }
            )
        overlay = {
            "classification": None,
            "detections": [],
            "masks": masks,
        }
        summary = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Показано масок: {visible} из {total}. Порог {threshold:.0%} · {latency:.0f} мс · {device}. Это не оценка качества.",
        ).format(
            visible=len(visible_predictions),
            total=len(predictions),
            threshold=threshold,
            latency=latency,
            device=device,
        )
    else:
        raise RuntimeError("Inference worker returned an unsupported task")

    workspace._inference_index = index
    workspace.inference_canvas.show(overlay)
    workspace.training_panel.set_inference_preview(
        position=index + 1,
        total=len(results),
        image_name=str(result["image_name"]),
        summary=summary,
    )
    workspace._update_context_label()


def show_previous_inference_result(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._inference_index > 0:
        workspace._show_inference_result(
            workspace._inference_index - 1,
            open_image=True,
        )


def show_next_inference_result(workspace: LearningWorkspaceCoordinator) -> None:
    payload = workspace._inference_result
    if payload is None:
        return
    if workspace._inference_index + 1 < len(payload["results"]):
        workspace._show_inference_result(
            workspace._inference_index + 1,
            open_image=True,
        )


def rerender_inference_result(
    workspace: LearningWorkspaceCoordinator, _threshold: float
) -> None:
    if workspace._inference_result is not None and workspace._inference_index >= 0:
        workspace._show_inference_result(
            workspace._inference_index,
            open_image=False,
        )


def close_inference_preview(
    workspace: LearningWorkspaceCoordinator, *, restore_sample: bool = True
) -> None:
    return_sample_id = workspace._inference_return_sample_id
    had_result = workspace._inference_result is not None
    workspace._inference_result = None
    workspace._inference_index = -1
    workspace._inference_return_sample_id = ""
    workspace.inference_canvas.clear()
    workspace.training_panel.clear_inference_preview()
    if not restore_sample or not workspace._active or workspace._store is None:
        workspace._update_context_label()
        return

    workspace.dataset_panel.setEnabled(True)
    if not had_result:
        workspace._update_context_label()
        return
    if isinstance(workspace._store, DetectionDraftStore):
        workspace.detection_canvas.activate()
    elif isinstance(workspace._store, SegmentationDraftStore):
        workspace.segmentation_canvas.activate()
    if return_sample_id:
        workspace._open_sample(return_sample_id)
    else:
        workspace._open_latest_dataset_sample_if_available()
    workspace._register_history()
    workspace._update_context_label()
