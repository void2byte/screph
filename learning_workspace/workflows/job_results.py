"""Job results.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from runtime.qt_jobs import JobResult, JobStatus
from training_experiments import (
    FinalEvaluationResult,
)
from training_experiments.result_publication import TrainingRunResult

from ..capture_import import CaptureImportPlan, MaterializedCaptureImport
from ..folder_import import ImageImportPlan, MaterializedImageImport

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def on_job_finished(workspace: LearningWorkspaceCoordinator, result: JobResult) -> None:
    # This is the GUI owner's terminal ordering, independent of worker/runtime
    # generations. A nested finished job revokes an older callback's projection.
    workspace._job_terminal_revision = getattr(workspace, "_job_terminal_revision", 0) + 1
    attempt = getattr(workspace, "_model_delivery_attempts", {}).get(result.request.operation)
    if attempt is not None:
        from .model_delivery import finish_model_delivery_job
        finish_model_delivery_job(workspace, attempt, result)
        return
    kind = workspace._job_kind
    workspace._job_kind = ""
    if kind == "pretrained-weights-install":
        workspace._finish_pretrained_weights_install(result)
        return
    if kind == "prompt-model-install":
        workspace._finish_prompt_model_install(result)
        return
    if kind == "mask-propagation-model-install":
        workspace._finish_mask_propagation_model_install(result)
        return
    if result.status is not JobStatus.SUCCEEDED:
        if kind.startswith("import-"):
            workspace._pending_import_context = None
            workspace.dataset_panel.set_busy(False)
            workspace._pending_import_plan = None
        elif kind in {"capture-import-plan", "capture-import-materialize"}:
            workspace._pending_capture_import_context = None
            workspace.dataset_panel.set_busy(False)
            pending = workspace._pending_capture_import_plan
            workspace._pending_capture_import_plan = None
            if pending is not None:
                pending.close()
        elif kind == "inference-preview":
            workspace.training_panel.clear_inference_preview()
            workspace.dataset_panel.setEnabled(True)
        elif kind == "segmentation-proposals":
            workspace.segmentation_panel.set_proposal_busy(False)
            processed = workspace._segmentation_proposal_processed_count
            total = workspace._segmentation_proposal_total_count
            created = workspace._segmentation_proposal_created_count
            workspace._clear_segmentation_proposals()
            workspace._refresh_segmentation_proposal_queue()
            if result.status is JobStatus.CANCELLED:
                workspace.segmentation_panel.status_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Создание остановлено: обработано {processed} из "
                        "{total} · сохранено новых масок {created}. "
                        "Разметка не изменена.",
                    ).format(
                        processed=processed,
                        total=total,
                        created=created,
                    )
                )
            elif result.status is JobStatus.STALE:
                workspace.segmentation_panel.status_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Черновик изменился во время обработки. Завершённые "
                        "предложения сохранены в очереди и требуют проверки.",
                    )
                )
            elif processed:
                workspace.segmentation_panel.status_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Пакет прерван после {processed} из {total}. "
                        "Завершённые результаты сохранены в очереди.",
                    ).format(processed=processed, total=total)
                )
        elif kind == "prompt-segmentation":
            workspace._pending_prompt_segmentation = None
            workspace.segmentation_panel.set_prompt_inference_busy(False)
            if result.status is JobStatus.CANCELLED:
                workspace.segmentation_panel.status_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Создание маски остановлено. Подсказки сохранены на Canvas.",
                    )
                )
            elif result.status is JobStatus.STALE:
                workspace.segmentation_panel.status_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Изображение или разметка изменились. Старый результат "
                        "не опубликован; задайте подсказки ещё раз.",
                    )
                )
        elif kind == "mask-propagation":
            workspace._pending_mask_propagation = None
            workspace.segmentation_panel.set_mask_propagation_busy(False)
            workspace._refresh_segmentation_proposal_queue()
            processed = workspace._mask_propagation_processed_count
            total = workspace._mask_propagation_total_count
            created = workspace._mask_propagation_created_count
            if result.status is JobStatus.CANCELLED:
                workspace.segmentation_panel.mask_propagation_context_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Перенос остановлен: обработано {processed} из {total} · "
                        "сохранено временных масок {created}. Разметка не изменена.",
                    ).format(
                        processed=processed,
                        total=total,
                        created=created,
                    )
                )
            elif result.status is JobStatus.STALE:
                workspace.segmentation_panel.mask_propagation_context_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Черновик изменился. Уже завершённые временные маски "
                        "сохранены в очереди; активная цепочка остановлена.",
                    )
                )
            elif processed:
                workspace.segmentation_panel.mask_propagation_context_label.setText(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Перенос прерван после {processed} из {total}. "
                        "Завершённые предложения сохранены в очереди.",
                    ).format(processed=processed, total=total)
                )
        elif kind == "final-evaluation":
            candidate = workspace._pending_final_evaluation_candidate
            workspace._pending_final_evaluation = None
            workspace._pending_final_evaluation_candidate = None
            if (
                result.status not in {JobStatus.CANCELLED, JobStatus.STALE}
                and isinstance(candidate, TrainingRunResult)
                and workspace._active
            ):
                workspace._refresh_final_evaluation(candidate)
            else:
                workspace.training_panel.set_final_evaluation_readiness(
                    available=False,
                    message=QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Финальная проверка не выполняется.",
                    ),
                )
        elif kind == "detection-format-export":
            workspace.detection_panel.set_busy(False)
        elif kind == "segmentation-format-export":
            workspace.segmentation_panel.set_busy(False)
        if result.status not in {JobStatus.CANCELLED, JobStatus.STALE}:
            message = (
                result.error.message if result.error is not None else "Unknown error"
            )
            workspace._show_operation_failure(message)
        return
    if kind == "capture-import-plan":
        plan = result.value
        if not isinstance(plan, CaptureImportPlan):
            workspace.dataset_panel.set_busy(False)
            workspace._show_operation_failure(
                "Capture import planner returned an invalid result"
            )
            return
        if not workspace._dataset_mutation_available():
            workspace.dataset_panel.set_busy(False)
            plan.close()
            return
        mutation_context = workspace._dataset_mutation_context()
        if not workspace._confirm_capture_import(plan):
            workspace.dataset_panel.set_busy(False)
            return
        try:
            workspace._require_dataset_mutation(context=mutation_context)
            workspace._start_capture_materialization(plan)
        except Exception as error:
            workspace.dataset_panel.set_busy(False)
            workspace._show_operation_failure(str(error))
        return
    if kind == "capture-import-materialize":
        workspace.dataset_panel.set_busy(False)
        materialized = result.value
        mutation_context = workspace._pending_capture_import_context
        workspace._pending_capture_import_context = None
        workspace._pending_capture_import_plan = None
        if (
            not isinstance(materialized, MaterializedCaptureImport)
            or mutation_context is None
            or workspace._store is None
        ):
            workspace._show_operation_failure(
                "Capture import materializer returned an invalid result"
            )
            return
        try:
            workspace._require_dataset_mutation(context=mutation_context)
            workspace._store.import_batch(
                classes=(),
                samples=materialized.samples,
                expected_revision=workspace._store.revision,
            )
            workspace.dataset_panel.refresh_after_import()
            workspace.training_panel.refresh_readiness()
            workspace.dataset_panel.status_label.setText(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Добавлено кадров: {count}. Дубликатов пропущено: "
                    "{duplicates}. Ошибок чтения: {issues}.",
                ).format(
                    count=len(materialized.samples),
                    duplicates=materialized.duplicate_count,
                    issues=materialized.issue_count,
                )
            )
            workspace._open_latest_dataset_sample_if_available()
        except Exception as error:
            logger.exception("Capture/Timeline import commit failed")
            workspace._show_operation_failure(str(error))
        return
    if kind == "final-evaluation":
        candidate = workspace._pending_final_evaluation_candidate
        workspace._pending_final_evaluation = None
        workspace._pending_final_evaluation_candidate = None
        evaluation = result.value
        if (
            not isinstance(candidate, TrainingRunResult)
            or not isinstance(evaluation, FinalEvaluationResult)
            or evaluation.source_run_id != candidate.run_id
            or evaluation.candidate_manifest_ref != candidate.candidate_manifest_ref
            or evaluation.candidate_manifest_digest
            != candidate.candidate_manifest_digest
        ):
            workspace.training_panel.set_final_evaluation_readiness(
                available=False,
                message=QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Результат финальной проверки не соответствует выбранному кандидату.",
                ),
            )
            workspace._show_operation_failure(
                "Final evaluation returned an invalid result"
            )
            return
        workspace._current_final_evaluation = evaluation
        workspace.training_panel.set_final_evaluation_result(evaluation)
        workspace._main_window.statusBar().showMessage(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Финальная проверка завершена и сохранена как EvaluationRun.",
            ),
            10000,
        )
        return
    if kind == "inference-preview":
        try:
            workspace._enter_inference_preview(result.value)
        except Exception as error:
            workspace._close_inference_preview()
            workspace._show_operation_failure(str(error))
        return
    if kind == "segmentation-proposals":
        workspace.segmentation_panel.set_proposal_busy(False)
        try:
            workspace._enter_segmentation_proposals(result.value)
        except Exception as error:
            workspace._clear_segmentation_proposals()
            workspace._refresh_segmentation_proposal_queue()
            workspace._show_operation_failure(str(error))
        return
    if kind == "prompt-segmentation":
        workspace.segmentation_panel.set_prompt_inference_busy(False)
        try:
            workspace._publish_prompt_segmentation_result(result.value)
        except Exception as error:
            workspace._pending_prompt_segmentation = None
            workspace._show_operation_failure(str(error))
        return
    if kind == "mask-propagation":
        workspace.segmentation_panel.set_mask_propagation_busy(False)
        try:
            workspace._enter_mask_propagation_result(result.value)
        except Exception as error:
            workspace._pending_mask_propagation = None
            workspace._refresh_segmentation_proposal_queue()
            workspace._show_operation_failure(str(error))
        return
    if kind == "detection-format-export":
        workspace.detection_panel.set_busy(False)
        exported = result.value
        if not isinstance(exported, dict) or not isinstance(
            exported.get("path"),
            str,
        ):
            workspace._show_operation_failure(
                "Detection export returned an invalid result"
            )
            return
        destination = exported["path"]
        workspace.detection_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Экспорт завершён: {path}",
            ).format(path=destination)
        )
        workspace._main_window.statusBar().showMessage(destination, 10000)
        return
    if kind == "segmentation-format-export":
        workspace.segmentation_panel.set_busy(False)
        exported = result.value
        if not isinstance(exported, dict) or not isinstance(
            exported.get("path"),
            str,
        ):
            workspace._show_operation_failure(
                "Segmentation export returned an invalid result"
            )
            return
        destination = exported["path"]
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Экспорт точных масок завершён: {path}",
            ).format(path=destination)
        )
        workspace._main_window.statusBar().showMessage(destination, 10000)
        return
    if kind == "import-plan":
        plan = result.value
        if not isinstance(plan, ImageImportPlan):
            workspace.dataset_panel.set_busy(False)
            workspace._show_operation_failure(
                "Import planner returned an invalid result"
            )
            return
        if not workspace._dataset_mutation_available():
            workspace.dataset_panel.set_busy(False)
            return
        mutation_context = workspace._dataset_mutation_context()
        if not workspace._confirm_import(plan):
            workspace.dataset_panel.set_busy(False)
            return
        try:
            workspace._require_dataset_mutation(context=mutation_context)
            workspace._start_materialization(plan)
        except Exception as error:
            workspace.dataset_panel.set_busy(False)
            workspace._pending_import_plan = None
            workspace._show_operation_failure(str(error))
        return
    if kind == "import-materialize":
        workspace.dataset_panel.set_busy(False)
        materialized = result.value
        mutation_context = workspace._pending_import_context
        workspace._pending_import_context = None
        plan = workspace._pending_import_plan
        workspace._pending_import_plan = None
        if (
            not isinstance(materialized, MaterializedImageImport)
            or mutation_context is None
            or plan is None
            or workspace._store is None
        ):
            workspace._show_operation_failure(
                "Import materializer returned an invalid result"
            )
            return
        try:
            workspace._require_dataset_mutation(context=mutation_context)
            workspace._store.import_batch(
                classes=plan.new_classes,
                samples=materialized.samples,
                expected_revision=workspace._store.revision,
            )
            workspace.dataset_panel.refresh_after_import()
            workspace.training_panel.refresh_readiness()
            workspace.dataset_panel.status_label.setText(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Добавлено изображений: {count}. Повторно использовано: {reused}.",
                ).format(
                    count=len(materialized.samples),
                    reused=materialized.reused_artifact_count,
                )
            )
            workspace._open_latest_dataset_sample_if_available()
        except Exception as error:
            logger.exception("Learning import commit failed")
            workspace._show_operation_failure(str(error))
