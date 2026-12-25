"""Training.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import json

from ui_common import notifications

from collections.abc import Mapping
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QFileDialog

from learning_data import DetectionDraftStore, SegmentationDraftStore
from training_experiments.result_publication import TrainingRunResult
from training_experiments.training_mode_policy import require_training_model_allowed

from ..training_controller import (
    ImageTrainingController,
    TrainingEnvironmentProbeResult,
    TrainingRunSummary,
)
from ..training_environment_dialog import TrainingEnvironmentDialog
from ..training_panel import TrainingLaunchRequest

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def start_training(
    workspace: LearningWorkspaceCoordinator, request: TrainingLaunchRequest
) -> None:
    if workspace._job_controller.is_running:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Дождитесь завершения текущей операции.",
            )
        )
        return
    controller = workspace._training_controller
    if controller is None:
        workspace._show_operation_failure("Training controller is unavailable")
        return
    try:
        controller.start(request)
    except Exception as error:
        logger.exception("Learning training start failed")
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Не удалось запустить обучение через ML-компоненты Screph: {error}",
            ).format(error=str(error))
        )


def load_training_runtime_status(workspace: LearningWorkspaceCoordinator) -> None:
    try:
        snapshot = workspace._runtime_dependency_service.load_snapshot()
    except Exception as error:
        logger.exception("Cannot load Learning ML runtime status")
        workspace._ml_runtime_status = "broken"
        workspace.training_panel.set_runtime_dependency_status(
            "broken",
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Не удалось прочитать состояние ML-компонентов: {error}",
            ).format(error=str(error)),
            repair_available=True,
        )
        workspace._sync_canvas_annotation_actions()
        return
    workspace._on_runtime_dependency_snapshot(snapshot)


def on_runtime_dependency_snapshot(
    workspace: LearningWorkspaceCoordinator, snapshot
) -> None:
    component = next(
        (
            item
            for item in getattr(snapshot, "components", ())
            if getattr(item, "id", "") == "ml.runtime"
        ),
        None,
    )
    if component is None:
        status = "broken"
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Компонент ml.runtime отсутствует в manifest Screph.",
        )
    else:
        status = str(getattr(component, "status", "unknown") or "unknown")
        title = str(getattr(component, "title", "ML dependencies") or "ML dependencies")
        version = str(getattr(component, "version", "") or "")
        error = str(getattr(component, "last_error", "") or "")
        if status == "valid":
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "{title} установлены{version}.",
            ).format(
                title=title,
                version=(f" · Python {version}" if version else ""),
            )
        elif status == "unknown":
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "{title} ещё не проверены. Откройте компоненты и зависимости.",
            ).format(title=title)
        elif status == "skipped":
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "{title} отключены. Включите их в компонентах и зависимостях.",
            ).format(title=title)
        else:
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "{title} не готовы{error}.",
            ).format(
                title=title,
                error=(f": {error}" if error else ""),
            )
    workspace._ml_runtime_status = status
    package_overrides = (
        getattr(component, "package_overrides", {}) if component is not None else {}
    )
    sam2_policy = (
        package_overrides.get("sam-2", {})
        if isinstance(package_overrides, Mapping)
        else {}
    )
    workspace._sam2_runtime_enabled = bool(
        isinstance(sam2_policy, Mapping) and sam2_policy.get("enabled", False)
    )
    workspace.training_panel.set_runtime_dependency_status(
        status,
        message,
        repair_available=True,
        runtime_identity=json.dumps(
            {
                name: getattr(component, name, "")
                for name in (
                    "effective_source", "path", "version", "platform",
                    "external_payload_path", "package_overrides",
                )
            },
            sort_keys=True,
        ),
    )
    workspace._sync_canvas_annotation_actions()
    workspace._refresh_prompt_model_status()
    workspace._refresh_mask_propagation_provider_status()
    if status == "valid":
        workspace._request_training_environment_probe()


def request_training_environment_probe(
    workspace: LearningWorkspaceCoordinator,
    task_ref: str = "",
    architecture: str = "",
) -> None:
    requested_task = str(task_ref or workspace.training_panel.training_task_ref)
    requested_architecture = str(
        architecture or workspace.training_panel.training_architecture
    )
    if (
        workspace._ml_runtime_status != "valid"
        or not requested_task
        or not requested_architecture
        or not workspace.training_panel.needs_environment_probe(requested_task, requested_architecture)
    ):
        return
    try:
        require_training_model_allowed(
            workspace._current_program_mode(), requested_task, requested_architecture,
        )
    except ValueError:
        # Retained unavailable subjects remain inspectable; projection is passive.
        return
    controller = workspace._training_controller
    if controller is None or controller.is_running:
        return
    try:
        controller.probe_environment(
            task_ref=requested_task,
            architecture=requested_architecture,
        )
    except Exception:
        logger.exception("Learning ML runtime probe could not start")


def on_environment_probe_ready(
    workspace: LearningWorkspaceCoordinator,
    result: TrainingEnvironmentProbeResult,
) -> None:
    if not workspace.training_panel.set_environment_probe_result(result):
        workspace._request_training_environment_probe()


def on_environment_probe_failed(
    workspace: LearningWorkspaceCoordinator,
    request_id: str,
    task_ref: str,
    architecture: str,
    message: str,
) -> None:
    if not workspace.training_panel.set_environment_probe_failure(
        request_id,
        task_ref,
        architecture,
        message,
    ):
        workspace._request_training_environment_probe()


def open_training_runtime_dependencies(
    workspace: LearningWorkspaceCoordinator, component_id: str
) -> bool:
    if str(component_id or "ml.runtime") != "ml.runtime":
        return False
    if workspace._ml_runtime_status == "valid":
        workspace._request_training_environment_probe()
        return True
    dialog = workspace._training_environment_dialog
    if dialog is None:
        dialog = TrainingEnvironmentDialog(
            settings_manager=workspace._settings_manager,
            advanced_settings_opener=workspace._runtime_dependencies_opener,
            parent=workspace._main_window,
        )
        dialog.status_changed.connect(workspace._load_training_runtime_status)
        dialog.environment_ready.connect(workspace._on_training_environment_ready)
        workspace._training_environment_dialog = dialog
    if dialog.component_status == "valid":
        workspace._on_training_environment_ready()
        return True
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    QTimer.singleShot(
        0,
        lambda current=dialog: (
            current.refresh_status() if current.isVisible() else None
        ),
    )
    return True


def on_training_environment_ready(workspace: LearningWorkspaceCoordinator) -> None:
    dialog = workspace._training_environment_dialog
    if dialog is not None and dialog.isVisible():
        dialog.close()
    workspace._load_training_runtime_status()
    workspace._request_training_environment_probe()


def create_training_controller(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._dispose_training_controller()
    if workspace._scope_root is None:
        return
    controller = ImageTrainingController(
        workspace_root=workspace._scope_root,
        settings_manager=getattr(workspace._main_window, "settings_manager", None),
        runtime_dependency_service=workspace._runtime_dependency_service,
        program_mode_provider=workspace._current_program_mode,
        parent=workspace,
    )
    controller.running_changed.connect(workspace._on_training_running_changed)
    controller.phase_changed.connect(workspace._on_training_phase_changed)
    controller.progress_changed.connect(workspace._on_training_progress_changed)
    controller.preprocessing_preview_ready.connect(
        workspace._on_preprocessing_preview_ready
    )
    controller.environment_probe_started.connect(
        workspace.training_panel.set_environment_probe_busy
    )
    controller.environment_probe_ready.connect(workspace._on_environment_probe_ready)
    controller.environment_probe_failed.connect(workspace._on_environment_probe_failed)
    controller.resume_available.connect(workspace._on_training_resume_available)
    controller.resume_cleared.connect(workspace.training_panel.clear_interrupted_run)
    controller.run_history_changed.connect(workspace.training_panel.set_run_history)
    controller.run_history_changed.connect(workspace._on_project_map_run_history)
    controller.displayed_run_changed.connect(workspace.training_panel.set_displayed_run)
    controller.dataset_version_published.connect(workspace._refresh_promoted_models)
    controller.dataset_version_published.connect(workspace.project_map_lineage_changed)
    controller.completed.connect(workspace._on_training_completed)
    controller.failed.connect(workspace._on_training_failed)
    controller.cancelled.connect(workspace._on_training_cancelled)
    workspace._training_controller = controller
    controller.refresh_run_history()
    if not controller.reattach_existing_run():
        workspace._request_training_environment_probe()


def dispose_training_controller(workspace: LearningWorkspaceCoordinator) -> None:
    controller = workspace._training_controller
    workspace._training_controller = None
    if controller is None:
        return
    # The application's lanes retain native owners beyond this QObject.
    controller.request_shutdown()
    controller.deleteLater()
    workspace.training_panel.set_running(False)
    workspace.training_panel.set_displayed_run(None)
    workspace.training_panel.clear_interrupted_run()
    workspace.training_panel.set_run_history(())


def cancel_training(workspace: LearningWorkspaceCoordinator) -> None:
    controller = workspace._training_controller
    if controller is not None:
        # cleanup_pending retries the same retained owner through this action.
        controller.cancel()


def export_run_snapshot(
    workspace: LearningWorkspaceCoordinator, summary: object
) -> None:
    controller = workspace._training_controller
    if controller is None or not isinstance(summary, TrainingRunSummary):
        workspace._show_operation_failure("Training run snapshot is unavailable")
        return
    destination_parent = QFileDialog.getExistingDirectory(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Куда экспортировать снимок запуска",
        ),
    )
    if not destination_parent:
        return
    try:
        exported = controller.export_run_snapshot(
            summary.run_id,
            destination_parent,
        )
    except Exception as error:
        logger.exception("Training run snapshot export failed")
        workspace._show_operation_failure(str(error))
        return
    notifications.information(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Снимок запуска экспортирован",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Согласованный SQLite, manifest и {count} связанных артефактов сохранены:\n{path}",
        ).format(count=len(exported.artifacts), path=exported.directory),
    )
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Снимок запуска экспортирован",
        ),
        10000,
    )


def exact_runtime_project_identity(
    workspace: LearningWorkspaceCoordinator,
) -> tuple[str, str]:
    context_provider = getattr(
        workspace._main_window,
        "temporal_project_context_provider",
        None,
    )
    if not callable(context_provider):
        raise RuntimeError("Exact Selector project context is unavailable")
    project_binding = context_provider()
    project_id = str(getattr(project_binding, "project_ref", "") or "").strip()
    project_generation = getattr(
        project_binding,
        "project_generation",
        None,
    )
    if not project_id:
        raise RuntimeError("Exact Selector project identity is unresolved")
    if (
        isinstance(project_generation, bool)
        or not isinstance(project_generation, int)
        or project_generation < 0
    ):
        raise RuntimeError("Selector project generation is invalid")
    return project_id, f"generation:{project_generation}"


def open_training_run_runtime(
    workspace: LearningWorkspaceCoordinator, summary: object
) -> None:
    controller = workspace._training_controller
    if (
        controller is None
        or not isinstance(summary, TrainingRunSummary)
        or not summary.snapshot_available
    ):
        workspace._show_operation_failure("Training run Runtime is unavailable")
        return
    try:
        project_id, project_revision = workspace._exact_runtime_project_identity()
        observer_ref = controller.training_run_observer_ref(
            summary.run_id,
            project_id=project_id,
            project_revision=project_revision,
        )
        from learning_workspace.training_runtime_launcher import (
            open_training_run_run_inspection,
        )

        window = open_training_run_run_inspection(
            observer_ref=observer_ref,
            project_id=project_id,
            project_revision=project_revision,
            main_window=workspace._main_window,
            parent=workspace._main_window,
        )
    except Exception as error:
        logger.exception("Training run Runtime handoff failed")
        workspace._show_operation_failure(str(error))
        return
    if window is None:
        return
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Открыто наблюдение за запуском {run_id}",
        ).format(run_id=summary.run_id),
        10000,
    )


def compare_training_runs(
    workspace: LearningWorkspaceCoordinator, summaries: object
) -> None:
    controller = workspace._training_controller
    if (
        controller is None
        or not isinstance(summaries, tuple)
        or len(summaries) != 2
        or not all(isinstance(item, TrainingRunSummary) for item in summaries)
    ):
        workspace._show_operation_failure("Training run comparison is unavailable")
        return
    left, right = summaries
    try:
        comparison = controller.compare_runs(left.run_id, right.run_id)
    except Exception as error:
        logger.exception("Training run comparison failed")
        workspace._show_operation_failure(str(error))
        return
    workspace.training_panel.set_run_comparison(comparison)
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сравнение завершённых запусков обновлено",
        ),
        10000,
    )


def on_training_running_changed(
    workspace: LearningWorkspaceCoordinator, running: bool
) -> None:
    if not running:
        workspace._pending_preprocessing_preview = None
        workspace._close_preprocessing_preview()
    if running:
        workspace._unregister_history()
        workspace.detection_canvas.deactivate()
        workspace.segmentation_canvas.deactivate()
    elif workspace._active:
        if isinstance(workspace._store, DetectionDraftStore):
            workspace.detection_canvas.activate()
        elif isinstance(workspace._store, SegmentationDraftStore):
            workspace.segmentation_canvas.activate()
        sample_id = workspace.canvas_adapter.current_sample_id
        if sample_id:
            workspace._open_sample(sample_id)
        workspace._register_history()
    workspace.training_panel.set_running(running)
    if running:
        workspace.training_panel.set_progress(
            0.0,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Подготавливаем неизменяемый запуск…",
            ),
        )
        workspace.training_panel.set_preprocessing_preview_busy(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Фиксируем DatasetVersion и ExperimentSpec…",
            )
        )
    workspace.dataset_panel.setEnabled(not running)
    workspace._sync_canvas_annotation_actions()


def on_training_phase_changed(
    workspace: LearningWorkspaceCoordinator, _phase: str, message: str
) -> None:
    workspace.training_panel.set_status_message(message)


def on_training_progress_changed(
    workspace: LearningWorkspaceCoordinator, fraction: float, payload: object
) -> None:
    event = payload if isinstance(payload, dict) else {}
    epoch = int(event.get("epoch") or 0)
    epochs = int(event.get("epochs") or 0)
    phase = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Эпоха {epoch} из {epochs}",
        ).format(epoch=epoch, epochs=epochs)
        if epoch and epochs
        else QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Завершаем обучение…",
        )
    )
    workspace.training_panel.set_progress(fraction, phase)
    metric_rows: list[tuple[str, str]] = []
    for key, label in (
        ("accuracy", "Accuracy"),
        ("macro_f1", "Macro F1"),
        ("map50", "mAP@0.50"),
        ("map50_95", "mAP@0.50:0.95"),
        ("mask_map50", "Mask mAP@0.50"),
        ("mask_map50_95", "Mask mAP@0.50:0.95"),
        ("mask_precision", "Mask precision"),
        ("mask_recall", "Mask recall"),
        ("precision", "Precision"),
        ("recall", "Recall"),
        ("train_loss", "Train loss"),
        ("validation_loss", "Validation loss"),
    ):
        value = event.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metric_rows.append((label, f"{float(value):.4f}"))
    if metric_rows:
        workspace.training_panel.set_metrics(tuple(metric_rows))


def on_training_completed(
    workspace: LearningWorkspaceCoordinator, result: TrainingRunResult
) -> None:
    metrics = dict(result.metrics)
    workspace.training_panel.set_progress(
        1.0,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Обучение завершено. Модель сохранена как кандидат.",
        ),
    )
    metric_rows = tuple(
        (label, f"{float(metrics[key]):.4f}")
        for key, label in (
            ("accuracy", "Accuracy"),
            ("macro_f1", "Macro F1"),
            ("map50", "mAP@0.50"),
            ("map50_95", "mAP@0.50:0.95"),
            ("mask_map50", "Mask mAP@0.50"),
            ("mask_map50_95", "Mask mAP@0.50:0.95"),
            ("mask_precision", "Mask precision"),
            ("mask_recall", "Mask recall"),
            ("precision", "Precision"),
            ("recall", "Recall"),
            ("train_loss", "Train loss"),
            ("validation_loss", "Validation loss"),
        )
        if isinstance(metrics.get(key), (int, float))
        and not isinstance(metrics.get(key), bool)
    )
    workspace.training_panel.set_metrics(metric_rows)
    workspace.training_panel.set_evaluation_details(metrics)
    workspace.training_panel.set_completed_training(result)
    workspace._refresh_final_evaluation(result)
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Кандидат модели создан: {run_id}",
        ).format(run_id=result.run_id),
        10000,
    )
