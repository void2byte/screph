"""Evaluation.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    CorrectionDraftForkRequest,
    CorrectionDraftLineage,
    fork_correction_draft,
)
from training_experiments import (
    FinalEvaluationRequest,
    FinalEvaluationResult,
    FrozenFinalEvaluation,
    load_final_evaluation_results,
    prepare_final_evaluation,
    publish_final_evaluation_result,
)
from training_experiments.final_evaluation_worker import (
    FINAL_EVALUATION_WORKER_SPEC_FORMAT,
)
from training_experiments.result_publication import TrainingRunResult

from ..ml_process_jobs import MlProcessOperation
from ..training_panel import TrainingCorrectionRequest

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def refresh_final_evaluation(
    workspace: LearningWorkspaceCoordinator, candidate: TrainingRunResult
) -> None:
    workspace._current_final_evaluation = None
    artifacts = workspace._artifacts
    if artifacts is None:
        workspace.training_panel.set_final_evaluation_readiness(
            available=False,
            message=QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Хранилище артефактов недоступно; финальную проверку нельзя подготовить.",
            ),
        )
        return
    try:
        existing = load_final_evaluation_results(
            artifacts.root_dir,
            candidate_manifest_ref=candidate.candidate_manifest_ref,
            candidate_manifest_digest=candidate.candidate_manifest_digest,
        )
        if existing:
            workspace._current_final_evaluation = existing[0]
            workspace.training_panel.set_final_evaluation_result(existing[0])
            return
        if artifacts.current_digest(candidate.dataset_version_ref) != (
            candidate.dataset_version_digest
        ):
            raise RuntimeError("DatasetVersion digest changed")
        dataset = artifacts.load_json(candidate.dataset_version_ref)
        if not isinstance(dataset, dict):
            raise RuntimeError("DatasetVersion must be an object")
        if dataset.get("test_policy") != "locked":
            workspace.training_panel.set_final_evaluation_readiness(
                available=False,
                message=QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Эта версия — train/validation-прототип: данных недостаточно для отдельного locked test. Добавьте примеры каждого класса и запустите новый кандидат.",
                ),
            )
            return
        transform_ref = {
            CLASSIFICATION_TASK_REF: "transform:classification-locked-test-view-v1",
            DETECTION_TASK_REF: "transform:detection-locked-test-view-v1",
            INSTANCE_SEGMENTATION_TASK_REF: "transform:segmentation-locked-test-view-v1",
        }.get(str(dataset.get("task_ref") or ""))
        if transform_ref is None:
            raise RuntimeError("DatasetVersion task is unsupported")
        transform = next(
            (
                item
                for item in dataset.get("materialized_transforms", ())
                if isinstance(item, dict) and item.get("transform_ref") == transform_ref
            ),
            None,
        )
        if transform is None or artifacts.current_digest(
            str(transform.get("artifact_ref") or "")
        ) != str(transform.get("content_sha256") or ""):
            raise RuntimeError("Locked test materialization is unavailable")
        test_path = artifacts.resolve_ref(str(transform["artifact_ref"]))
        with test_path.open("r", encoding="utf-8") as stream:
            test_count = sum(1 for line in stream if line.strip())
        if test_count < 1:
            raise RuntimeError("Locked test materialization is empty")
    except Exception as error:
        logger.exception("Final-evaluation readiness could not be established")
        workspace.training_panel.set_final_evaluation_readiness(
            available=False,
            message=QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Финальная проверка недоступна: {error}",
            ).format(error=str(error)),
        )
        return
    workspace.training_panel.set_final_evaluation_readiness(
        available=True,
        message=QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Locked test отделён от обучения ({count} изображений). Запускайте эту проверку только после выбора окончательного кандидата: результат нельзя использовать для настройки recipe или порога.",
        ).format(count=test_count),
    )


def request_final_evaluation(
    workspace: LearningWorkspaceCoordinator, candidate: object
) -> None:
    if (
        not isinstance(candidate, TrainingRunResult)
        or workspace._artifacts is None
        or workspace._job_controller.is_running
    ):
        return
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Открыть locked test?",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Screph откроет ранее скрытый test split и запишет неизменяемый receipt доступа. Делайте это после выбора окончательного кандидата; результат не следует использовать для подбора эпох, аугментаций или порога. Продолжить?",
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return
    try:
        command = tuple(
            workspace._runtime_dependency_service.python_command_for_component(
                "ml.runtime"
            )
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        frozen = prepare_final_evaluation(
            FinalEvaluationRequest(
                artifact_root=str(workspace._artifacts.root_dir),
                source_run_id=candidate.run_id,
                candidate_manifest_ref=candidate.candidate_manifest_ref,
                candidate_manifest_digest=candidate.candidate_manifest_digest,
                device=workspace.training_panel.inference_device,
            )
        )
        workspace._pending_final_evaluation = frozen
        workspace._pending_final_evaluation_candidate = candidate
        workspace._job_kind = "final-evaluation"
        workspace.training_panel.set_final_evaluation_busy(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Финальная проверка выполняется в изолированном ML-процессе…",
            )
        )
        artifact_root = str(workspace._artifacts.root_dir)
        operation = MlProcessOperation()
        job = workspace._final_evaluation_job
        workspace._job_controller.start(
            "learning.model.final_evaluation",
            lambda request, token: operation.execute(
                request, token,
                lambda: job(command, frozen, artifact_root, token, operation),
            ),
            context_revision=workspace._job_context_revision(),
            resource=operation,
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace._pending_final_evaluation = None
        workspace._pending_final_evaluation_candidate = None
        workspace._refresh_final_evaluation(candidate)
        workspace._show_operation_failure(str(error))


def final_evaluation_job(
    command: tuple[str, ...],
    frozen: FrozenFinalEvaluation,
    artifact_root: str,
    token,
    operation: MlProcessOperation,
) -> FinalEvaluationResult:
    worker_spec = {
        "format": FINAL_EVALUATION_WORKER_SPEC_FORMAT,
        "artifact_root": artifact_root,
        "evaluation_spec_ref": frozen.spec_ref,
        "evaluation_spec_digest": frozen.spec_digest,
    }
    return operation.run_json(
        command, "evaluation", "training_experiments.final_evaluation_worker", token,
        build_spec=lambda _root: worker_spec,
        temp_prefix="screph-final-evaluation-", timeout_seconds=3600,
        post_cleanup=lambda payload, _root: publish_final_evaluation_result(
            frozen, payload, artifact_root=artifact_root,
        ),
    )


def open_evaluation_error_sample(
    workspace: LearningWorkspaceCoordinator, sample_id: str
) -> None:
    if workspace._inference_result is not None:
        workspace._close_inference_preview()
    if not workspace._active:
        workspace.activate()
    index = workspace.dataset_panel.model.ensure_sample_loaded(sample_id)
    if not index.isValid():
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Изображение ошибки больше не принадлежит текущему draft: {sample_id}",
            ).format(sample_id=sample_id)
        )
        return
    workspace.dataset_panel.sample_view.setCurrentIndex(index)
    workspace.dataset_panel.sample_view.scrollTo(index)
    workspace._open_sample(sample_id)


def create_correction_draft(
    workspace: LearningWorkspaceCoordinator, request: object
) -> None:
    if (
        not isinstance(request, TrainingCorrectionRequest)
        or not isinstance(request.candidate, TrainingRunResult)
        or workspace._store is None
        or workspace._artifacts is None
        or workspace._scope_root is None
        or (
            request.evaluation is not None
            and not isinstance(request.evaluation, FinalEvaluationResult)
        )
    ):
        workspace._show_operation_failure(
            "Correction draft request does not match the active training result"
        )
        return
    summary = workspace._store.summary()
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Новый черновик исправлений",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Создать связанный черновик для {count} ошибок?\n\n"
            "Оценённая версия останется неизменной. Screph откроет первую "
            "ошибку на существующем Canvas, а следующая версия сохранит diff.",
        ).format(count=len(request.sample_ids)),
    )
    if answer != QMessageBox.StandardButton.Yes:
        return

    token = uuid4().hex
    destination = workspace._scope_root / "datasets" / token / "draft.sqlite3"
    suffix = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        " — исправления модели",
    )
    name = summary.name[: 160 - len(suffix)].rstrip() + suffix
    candidate = request.candidate
    evaluation = request.evaluation
    if evaluation is not None and (
        evaluation.source_run_id != candidate.run_id
        or evaluation.candidate_manifest_ref != candidate.candidate_manifest_ref
        or evaluation.candidate_manifest_digest != candidate.candidate_manifest_digest
    ):
        workspace._show_operation_failure(
            "Correction EvaluationRun does not match the selected candidate"
        )
        return
    evaluation_run_id = (
        evaluation.evaluation_id if evaluation is not None else candidate.run_id
    )
    evaluation_metrics_ref = (
        evaluation.metrics_ref if evaluation is not None else candidate.metrics_ref
    )
    evaluation_metrics_digest = (
        evaluation.metrics_digest
        if evaluation is not None
        else candidate.metrics_digest
    )
    try:
        forked = fork_correction_draft(
            CorrectionDraftForkRequest(
                source_database_path=str(workspace._store.database_path),
                destination_database_path=str(destination),
                artifact_root=str(workspace._artifacts.root_dir),
                new_draft_id=f"dataset:{token}",
                new_name=name,
                lineage=CorrectionDraftLineage(
                    parent_version_ref=candidate.dataset_version_ref,
                    parent_version_digest=candidate.dataset_version_digest,
                    evaluation_run_id=evaluation_run_id,
                    evaluation_metrics_ref=evaluation_metrics_ref,
                    evaluation_metrics_digest=evaluation_metrics_digest,
                    correction_sample_ids=request.sample_ids,
                ),
            )
        )
        workspace._refresh_dataset_choices(preferred_path=forked.database_path)
        workspace._open_evaluation_error_sample(request.focus_sample_id)
        workspace.dataset_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Создан черновик исправлений. Очередь: {count}; исходная "
                "DatasetVersion не изменена.",
            ).format(count=len(request.sample_ids))
        )
        workspace._main_window.statusBar().showMessage(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Открыт новый черновик исправлений",
            ),
            10000,
        )
    except Exception as error:
        logger.exception("Learning correction draft creation failed")
        workspace._show_operation_failure(str(error))


def sync_correction_navigation(workspace: LearningWorkspaceCoordinator) -> None:
    lineage = (
        workspace._store.correction_lineage() if workspace._store is not None else None
    )
    visible = lineage is not None
    workspace.correction_separator.setVisible(visible)
    workspace.correction_previous_action.setVisible(visible)
    workspace.correction_queue_label.setVisible(visible)
    workspace.correction_next_action.setVisible(visible)
    if lineage is None:
        workspace.correction_queue_label.clear()
        workspace.correction_previous_action.setEnabled(False)
        workspace.correction_next_action.setEnabled(False)
        return
    sample_ids = lineage.correction_sample_ids
    current_sample_id = workspace.canvas_adapter.current_sample_id
    try:
        index = sample_ids.index(current_sample_id)
    except ValueError:
        index = -1
    if index >= 0:
        queue_text = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Ошибка {position} из {total}",
        ).format(position=index + 1, total=len(sample_ids))
    else:
        queue_text = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Очередь исправлений: {total}",
        ).format(total=len(sample_ids))
    workspace.correction_queue_label.setText(queue_text)
    workspace.correction_previous_action.setEnabled(index > 0)
    workspace.correction_next_action.setEnabled(index < len(sample_ids) - 1)


def navigate_correction(workspace: LearningWorkspaceCoordinator, offset: int) -> None:
    lineage = (
        workspace._store.correction_lineage() if workspace._store is not None else None
    )
    if lineage is None:
        return
    sample_ids = lineage.correction_sample_ids
    current_sample_id = workspace.canvas_adapter.current_sample_id
    try:
        current_index = sample_ids.index(current_sample_id)
    except ValueError:
        current_index = -1
    target_index = 0 if current_index < 0 else current_index + int(offset)
    if 0 <= target_index < len(sample_ids):
        workspace._open_evaluation_error_sample(sample_ids[target_index])
