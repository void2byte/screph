"""Model delivery.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog, QFileDialog

from learning_data import (
    INSTANCE_SEGMENTATION_TASK_REF,
    SegmentationDraftStore,
)
from training_experiments import (
    ModelPromotionRequest,
    PromotedModel,
    export_promoted_model,
    promote_candidate,
)
from training_experiments.model_application import (
    ModelApplicationProfile,
    ModelApplicationProfileError,
    ModelApplicationProfileValues,
    load_model_application_profile,
    update_model_application_profile,
)
from training_experiments.result_publication import TrainingRunResult
from project_core import ArtifactStore
from runtime.qt_jobs import CommittedJobValue, JobStatus

from ..model_application_dialog import ModelApplicationProfileDialog
from ..project_snapshot import export_learning_project_snapshot
from ..training_panel import ModelPromotionDialog

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


@dataclass(frozen=True, slots=True)
class ModelApplicationAuthority:
    project_ref: str
    project_generation: str
    scope_identity: str
    artifacts: ArtifactStore

    def matches(self, workspace) -> bool:
        try:
            current = model_application_authority(workspace)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False
        return (current.artifacts is self.artifacts
                and current.project_ref == self.project_ref
                and current.project_generation == self.project_generation
                and current.scope_identity == self.scope_identity)


def model_application_authority(workspace) -> ModelApplicationAuthority:
    from .training import exact_runtime_project_identity

    if (workspace._artifacts is None or not workspace._scope_identity
            or workspace._scope_identity != workspace._project_scope_identity()):
        raise RuntimeError("Model application project scope is unavailable")
    project_ref, generation = exact_runtime_project_identity(workspace)
    return ModelApplicationAuthority(project_ref, generation, workspace._scope_identity, workspace._artifacts)


@dataclass(frozen=True, slots=True)
class ModelDeliveryAttempt:
    operation: str
    kind: str
    authority: ModelApplicationAuthority
    admission_terminal_revision: int


def begin_model_delivery_request(workspace, authority, kind) -> ModelDeliveryAttempt:
    operation = {"promote-model": "learning.model.promote", "export-model": "learning.model.export",
                 "project-snapshot": "learning.project.snapshot"}[kind] + ":" + uuid4().hex
    attempt = ModelDeliveryAttempt(operation, kind, authority, workspace._job_terminal_revision)
    workspace._model_delivery_attempts[operation] = attempt
    workspace._model_delivery_attempt = attempt
    return attempt


def model_delivery_attempt_current(workspace, attempt, *, terminal_revision=None) -> bool:
    return (workspace._model_delivery_attempt is attempt
            and attempt.authority.matches(workspace)
            and workspace._job_terminal_revision == (
                attempt.admission_terminal_revision if terminal_revision is None else terminal_revision)
            and not workspace._job_controller.is_running)


def admit_model_delivery_request(workspace, attempt) -> bool:
    if not model_delivery_attempt_current(workspace, attempt):
        return False
    workspace._model_delivery_dispatch_attempt = attempt
    workspace._job_kind = attempt.kind
    return True


def abandon_model_delivery_request(workspace, attempt) -> bool:
    """Retire only an undispatched attempt; native startup may already own it."""
    controller = workspace._job_controller
    active = controller.active_request
    if controller.is_running and active is not None and active.operation == attempt.operation:
        return False
    workspace._model_delivery_attempts.pop(attempt.operation, None)
    if workspace._model_delivery_dispatch_attempt is attempt:
        workspace._model_delivery_dispatch_attempt = None
        workspace._pending_promotion_candidate = None
        workspace._pending_export_model = None
        if not controller.is_running and workspace._job_kind == attempt.kind:
            workspace._job_kind = ""
    return True


def finish_model_delivery_job(workspace, attempt, result) -> None:
    """Retain committed evidence before any reentrant GUI projection."""
    from project_core import FrozenProjectSnapshotBundle
    from training_experiments import ExportedModelBundle
    from ui_common import notifications

    kind = attempt.kind
    workspace._model_delivery_attempts.pop(attempt.operation, None)
    if result.committed:
        workspace._model_delivery_receipts.append((attempt, result))
    terminal_revision = workspace._job_terminal_revision
    if workspace._model_delivery_dispatch_attempt is attempt:
        workspace._model_delivery_dispatch_attempt = None
        if workspace._job_kind == kind:
            workspace._job_kind = ""
        workspace._pending_promotion_candidate = None
        workspace._pending_export_model = None

    def current():
        return model_delivery_attempt_current(workspace, attempt, terminal_revision=terminal_revision)

    if not current():
        return
    if kind == "project-snapshot":
        workspace._set_project_snapshot_enabled(True)
    else:
        workspace._set_model_job_busy(False)
    if not current():
        return
    if result.status is not JobStatus.SUCCEEDED:
        if result.status not in {JobStatus.CANCELLED, JobStatus.STALE}:
            workspace._show_operation_failure(
                result.error.message if result.error is not None else "Unknown error")
        return
    if not result.committed:
        workspace._show_operation_failure("Model delivery returned no publication receipt")
        return
    if kind == "promote-model":
        promoted = result.value
        if not isinstance(promoted, PromotedModel):
            workspace._show_operation_failure("Model promotion returned an invalid result")
            return
        workspace.training_panel.set_candidate(None)
        if not current():
            return
        workspace.project_map_lineage_changed.emit()
        if not current():
            return
        workspace._refresh_promoted_models()
        if not current():
            return
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Модель «{name}» стала основной для этого проекта.",
        ).format(name=promoted.name) if promoted.is_active else QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Модель «{name}» опубликована, но не стала основной. Выберите её в списке и нажмите «Сделать основной».",
        ).format(name=promoted.name)
        if not promoted.is_active:
            workspace._main_window.statusBar().showMessage(
                message + " " + promoted.activation_error, 15000)
            if not current():
                return
        workspace.training_panel.set_status_message(message)
    elif kind == "export-model":
        exported = result.value
        if not isinstance(exported, ExportedModelBundle):
            workspace._show_operation_failure("Model export returned an invalid result")
            return
        workspace.training_panel.set_status_message(QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "Модель экспортирована: {path}",
        ).format(path=exported.directory))
        if current():
            workspace._main_window.statusBar().showMessage(exported.directory, 10000)
    else:
        snapshot = result.value
        if not isinstance(snapshot, FrozenProjectSnapshotBundle):
            workspace._show_operation_failure("Project snapshot returned an invalid result")
            return
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "Снимок проекта создан:\n{path}",
        ).format(path=snapshot.directory)
        workspace._main_window.statusBar().showMessage(message, 15000)
        if current():
            notifications.information(workspace._main_window, QCoreApplication.translate(
                "LearningWorkspaceCoordinator", "Снимок проекта готов"), message)


def revoke_stale_model_application_dialogs(workspace) -> None:
    for model_id, dialog in tuple(workspace._model_application_dialogs.items()):
        authority = workspace._model_application_authorities.get(model_id)
        if authority is not None and authority.matches(workspace):
            continue
        workspace._model_application_dialogs.pop(model_id)
        workspace._model_application_authorities.pop(model_id, None)
        dialog.revoke_save_authority()


def on_training_failed(workspace: LearningWorkspaceCoordinator, message: str) -> None:
    workspace.training_panel.show_failure(message)
    workspace._main_window.statusBar().showMessage(str(message), 10000)


def on_training_cancelled(workspace: LearningWorkspaceCoordinator) -> None:
    workspace.training_panel.set_running(False)
    workspace.training_panel.set_status_message(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Обучение остановлено пользователем.",
        )
    )


def request_model_promotion(
    workspace: LearningWorkspaceCoordinator, candidate: TrainingRunResult
) -> None:
    if (
        not isinstance(candidate, TrainingRunResult)
        or workspace._job_controller.is_running
    ):
        return
    try:
        authority = model_application_authority(workspace)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return
    suggested_name = (
        f"{workspace._store.summary().name} · {candidate.run_id}"
        if workspace._store is not None
        else candidate.run_id
    )
    final_evaluation = workspace._current_final_evaluation
    if final_evaluation is not None and (
        final_evaluation.source_run_id != candidate.run_id
        or final_evaluation.candidate_manifest_ref != candidate.candidate_manifest_ref
        or final_evaluation.candidate_manifest_digest
        != candidate.candidate_manifest_digest
        or final_evaluation.dataset_version_ref != candidate.dataset_version_ref
        or final_evaluation.dataset_version_digest != candidate.dataset_version_digest
    ):
        final_evaluation = None
    attempt = begin_model_delivery_request(workspace, authority, "promote-model")
    try:
        dialog = ModelPromotionDialog(
            suggested_name=suggested_name,
            final_evaluation=final_evaluation,
            parent=workspace._main_window,
        )
        workspace._connect_voice_input_requests(dialog)
        if (not model_delivery_attempt_current(workspace, attempt)
                or dialog.exec() != QDialog.DialogCode.Accepted):
            abandon_model_delivery_request(workspace, attempt)
            return
        if not model_delivery_attempt_current(workspace, attempt):
            abandon_model_delivery_request(workspace, attempt)
            return
        values = dialog.values()
        request = ModelPromotionRequest(
            artifact_root=str(authority.artifacts.root_dir),
            candidate_manifest_ref=candidate.candidate_manifest_ref,
            candidate_manifest_digest=candidate.candidate_manifest_digest,
            name=values.name,
            model_description=values.model_description,
            intended_use=values.intended_use,
            confidence_threshold=values.confidence_threshold,
            note=values.note,
            final_evaluation_result_ref=(
                final_evaluation.result_ref if final_evaluation is not None else None
            ),
            final_evaluation_result_digest=(
                final_evaluation.result_digest if final_evaluation is not None else None
            ),
        )
    except Exception as error:
        abandon_model_delivery_request(workspace, attempt)
        if model_delivery_attempt_current(workspace, attempt):
            workspace._show_operation_failure(str(error))
        return
    if not admit_model_delivery_request(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    workspace._pending_promotion_candidate = candidate
    workspace._set_model_job_busy(True)
    if not model_delivery_attempt_current(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    workspace.training_panel.set_status_message(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Проверяем артефакты и создаём карточку основной модели…",
        )
    )
    if not model_delivery_attempt_current(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    try:
        workspace._job_controller.start(
            attempt.operation,
            lambda _job_request, token: workspace._promotion_job(request, token),
        )
    except Exception as error:
        if not abandon_model_delivery_request(workspace, attempt):
            return
        if not model_delivery_attempt_current(workspace, attempt):
            return
        workspace._set_model_job_busy(False)
        if model_delivery_attempt_current(workspace, attempt):
            workspace._show_operation_failure(str(error))


def promotion_job(request: ModelPromotionRequest, token):
    token.checkpoint()
    result = promote_candidate(request)
    return CommittedJobValue(result)


def request_model_export(
    workspace: LearningWorkspaceCoordinator, model: PromotedModel
) -> None:
    if (
        not isinstance(model, PromotedModel)
        or workspace._job_controller.is_running
        or workspace._artifacts is None
    ):
        return
    try:
        authority = model_application_authority(workspace)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return
    attempt = begin_model_delivery_request(workspace, authority, "export-model")
    try:
        destination = QFileDialog.getExistingDirectory(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Куда экспортировать модель",
            ),
        )
    except Exception as error:
        abandon_model_delivery_request(workspace, attempt)
        if model_delivery_attempt_current(workspace, attempt):
            workspace._show_operation_failure(str(error))
        return
    if not destination or not admit_model_delivery_request(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    artifact_root = str(authority.artifacts.root_dir)
    workspace._pending_export_model = model
    workspace._set_model_job_busy(True)
    if not model_delivery_attempt_current(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    workspace.training_panel.set_status_message(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Копируем модель и карточку…",
        )
    )
    if not model_delivery_attempt_current(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    try:
        workspace._job_controller.start(
            attempt.operation,
            lambda _job_request, token: workspace._export_job(
                model,
                artifact_root,
                destination,
                token,
            ),
        )
    except Exception as error:
        if not abandon_model_delivery_request(workspace, attempt):
            return
        if not model_delivery_attempt_current(workspace, attempt):
            return
        workspace._set_model_job_busy(False)
        if model_delivery_attempt_current(workspace, attempt):
            workspace._show_operation_failure(str(error))


def request_make_model_active(
    workspace: LearningWorkspaceCoordinator, model: PromotedModel
) -> None:
    owner = workspace._model_catalog_refresh
    previous = owner.current_result
    if (not isinstance(model, PromotedModel) or previous is None
            or not owner.matches(previous.request) or workspace._job_controller.is_running):
        return
    if not any(model == item for _task, catalog in previous.catalogs for item in catalog.models):
        return
    context = catalog_context(workspace)
    workspace.training_panel.set_project_models((), active_model_ids={}, current_task_ref=context.task_ref)
    workspace.segmentation_panel.set_proposal_model(None)
    workspace.training_panel.model_catalog_status.set_state("checking")
    owner.request(context, preferred_model_id=model.model_id, activate_model=model)


def request_model_application_profile(
    workspace: LearningWorkspaceCoordinator, model: PromotedModel
) -> None:
    if not isinstance(model, PromotedModel) or workspace._artifacts is None:
        return
    revoke_stale_model_application_dialogs(workspace)
    existing = workspace._model_application_dialogs.get(model.model_id)
    if existing is not None:
        existing.show()
        existing.raise_()
        existing.activateWindow()
        return
    try:
        authority = model_application_authority(workspace)
        current = load_model_application_profile(
            artifact_root=authority.artifacts.root_dir,
            model_id=model.model_id,
            task_ref=model.task_ref,
            model_manifest_ref=model.manifest_ref,
            model_manifest_digest=model.manifest_digest,
        )
        if current is None:
            raise RuntimeError("Promoted model application profile is missing")
        dialog = ModelApplicationProfileDialog(
            model_name=model.name,
            task_ref=model.task_ref,
            values=current.values,
            saved_values=current.values,
            profile=current,
            evaluation_status=model.evaluation_status,
            confidence_threshold=model.confidence_threshold,
            parent=workspace._main_window,
        )
        workspace._connect_voice_input_requests(dialog)
        workspace._model_application_dialogs[model.model_id] = dialog
        workspace._model_application_authorities[model.model_id] = authority
        dialog.save_requested.connect(
            lambda values, target=dialog, selected=model, origin=authority: (
                workspace._save_model_application_profile(
                    target,
                    selected,
                    values,
                    origin,
                )
            )
        )
        dialog.destroyed.connect(
            lambda *_args, model_id=model.model_id, target=dialog: (
                workspace._forget_model_application_dialog(model_id, target)
            )
        )
    except Exception as error:
        logger.exception("Model application profile could not be opened")
        workspace._show_operation_failure(str(error))
        return
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def forget_model_application_dialog(
    workspace: LearningWorkspaceCoordinator,
    model_id: str,
    dialog: ModelApplicationProfileDialog,
) -> None:
    if workspace._model_application_dialogs.get(model_id) is dialog:
        workspace._model_application_dialogs.pop(model_id, None)
        workspace._model_application_authorities.pop(model_id, None)


def save_model_application_profile(
    workspace: LearningWorkspaceCoordinator,
    dialog: ModelApplicationProfileDialog,
    model: PromotedModel,
    edited_values: ModelApplicationProfileValues,
    authority: ModelApplicationAuthority,
) -> None:
    if (
        workspace._model_application_dialogs.get(model.model_id) is not dialog
        or workspace._model_application_authorities.get(model.model_id) is not authority
    ):
        return
    if not authority.matches(workspace):
        revoke_stale_model_application_dialogs(workspace)
        return
    current = dialog.saved_profile
    if not isinstance(current, ModelApplicationProfile):
        dialog.show_save_error(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сохранённая версия профиля недоступна.",
            )
        )
        return
    try:
        saved = update_model_application_profile(
            artifact_root=authority.artifacts.root_dir,
            current=current,
            values=edited_values,
        )
    except ModelApplicationProfileError:
        try:
            latest = load_model_application_profile(
                artifact_root=authority.artifacts.root_dir,
                model_id=model.model_id,
                task_ref=model.task_ref,
                model_manifest_ref=model.manifest_ref,
                model_manifest_digest=model.manifest_digest,
            )
        except Exception as error:
            logger.exception("Model application profile reload failed")
            dialog.show_save_error(str(error))
            return
        if latest is None:
            dialog.show_save_error(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Профиль модели больше не существует.",
                )
            )
            return
        if latest.values == edited_values:
            saved = latest
        else:
            dialog.show_save_conflict(latest)
            return
    except Exception as error:
        logger.exception("Model application profile could not be saved")
        dialog.show_save_error(str(error))
        return
    workspace._refresh_promoted_models(preferred_model_id=model.model_id)
    workspace.training_panel.set_status_message(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Описание модели сохранено · версия {revision} · {handoff}.",
        ).format(
            revision=saved.revision,
            handoff=(
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "модель будет передана агенту, пока она основная",
                )
                if saved.values.include_in_final_program
                else QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "модель не включена в конечную программу",
                )
            ),
        )
    )
    dialog.mark_saved(saved)


def export_job(model, artifact_root, destination, token):
    token.checkpoint()
    result = export_promoted_model(
        model,
        artifact_root=artifact_root,
        destination_parent=destination,
    )
    return CommittedJobValue(result)


def request_project_snapshot(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._job_controller.is_running:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Дождитесь завершения текущей операции.",
            )
        )
        return
    workspace._ensure_project_scope()
    if workspace._scope_root is None:
        workspace._show_operation_failure("Learning project scope is unavailable")
        return
    try:
        authority = model_application_authority(workspace)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return
    scope_root = workspace._scope_root
    project_path = str(
        getattr(workspace._canvas_controller, "current_project_file_path", "") or ""
    ).strip()
    attempt = begin_model_delivery_request(workspace, authority, "project-snapshot")

    def current():
        return (model_delivery_attempt_current(workspace, attempt)
                and str(getattr(workspace._canvas_controller, "current_project_file_path", "") or "").strip()
                == project_path)

    try:
        if bool(getattr(workspace._main_window, "unsaved_changes", False)) or not (
            project_path and Path(project_path).is_file()
        ):
            action_handler = getattr(workspace._main_window, "action_handler", None)
            quick_save = getattr(action_handler, "quick_save", None)
            if not callable(quick_save) or not quick_save():
                abandon_model_delivery_request(workspace, attempt)
                return
            if not model_delivery_attempt_current(workspace, attempt):
                abandon_model_delivery_request(workspace, attempt)
                return
            project_path = str(
                getattr(workspace._canvas_controller, "current_project_file_path", "") or ""
            ).strip()
        if not project_path or not Path(project_path).is_file():
            abandon_model_delivery_request(workspace, attempt)
            if current():
                workspace._show_operation_failure(QCoreApplication.translate(
                    "LearningWorkspaceCoordinator", "Сначала сохраните текущий проект."))
            return
        destination_parent = QFileDialog.getExistingDirectory(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator", "Куда экспортировать снимок проекта",
            ),
            str(Path(project_path).parent),
        )
    except Exception as error:
        abandon_model_delivery_request(workspace, attempt)
        if current():
            workspace._show_operation_failure(str(error))
        return
    if not destination_parent or not current() or not admit_model_delivery_request(workspace, attempt):
        abandon_model_delivery_request(workspace, attempt)
        return
    destination = Path(destination_parent) / f"screph-project-snapshot-{uuid4().hex[:12]}"
    workspace._set_project_snapshot_enabled(False)
    if not current():
        abandon_model_delivery_request(workspace, attempt)
        return
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Фиксируем Canvas, датасеты, эксперименты и модели…",
        )
    )
    if not current():
        abandon_model_delivery_request(workspace, attempt)
        return
    try:
        workspace._job_controller.start(
            attempt.operation,
            lambda _request, token: workspace._project_snapshot_job(
                project_path, scope_root, destination, token,
            ),
        )
    except Exception as error:
        if not abandon_model_delivery_request(workspace, attempt):
            return
        if not current():
            return
        workspace._set_project_snapshot_enabled(True)
        if current():
            workspace._show_operation_failure(str(error))


def project_snapshot_job(project_path, scope_root, destination, token):
    token.checkpoint()
    result = export_learning_project_snapshot(
        project_path,
        scope_root,
        destination,
        checkpoint=token.checkpoint,
    )
    return CommittedJobValue(result)


def set_model_job_busy(workspace: LearningWorkspaceCoordinator, busy: bool) -> None:
    authority = model_application_authority(workspace)
    attempt = workspace._model_delivery_attempt
    terminal_revision = workspace._job_terminal_revision
    workspace.training_panel.set_running(busy)
    if (authority.matches(workspace) and workspace._model_delivery_attempt is attempt
            and workspace._job_terminal_revision == terminal_revision
            and not workspace._job_controller.is_running):
        workspace.dataset_panel.setEnabled(not busy)


def catalog_context(workspace: LearningWorkspaceCoordinator):
    """Read GUI/SQLite identity only here; workers receive the frozen value."""
    from ..model_catalog_refresh import CatalogContext
    from .training import exact_runtime_project_identity
    if workspace._artifacts is None:
        return None
    project_ref, project_generation = exact_runtime_project_identity(workspace)
    store = workspace._store
    return CatalogContext(
        project_ref, project_generation, workspace._scope_identity,
        str(workspace._artifacts.root_dir), str(workspace._current_database_path),
        store.draft_id if store is not None else "",
        store.summary().task_ref if store is not None else "",
        workspace._model_catalog_binding_generation,
    )


def refresh_promoted_models(
    workspace: LearningWorkspaceCoordinator,
    *,
    preferred_model_id: str | None = None,
) -> None:
    owner = workspace._model_catalog_refresh
    if owner.closed:
        return
    workspace.training_panel.dataset_version_combo.clear()
    selected = workspace.training_panel.promoted_combo.currentData()
    preferred_model_id = preferred_model_id or getattr(selected, "model_id", None)
    owner.invalidate()
    task = workspace._store.summary().task_ref if workspace._store is not None else ""
    workspace.training_panel.set_project_models((), active_model_ids={}, current_task_ref=task)
    workspace.segmentation_panel.set_proposal_model(None)
    try:
        context = catalog_context(workspace)
    except Exception as error:
        workspace.training_panel.model_catalog_status.set_state("failed", f"{type(error).__name__}: {error}")
        return
    if context is None:
        workspace.training_panel.model_catalog_status.set_state("idle")
        return
    workspace.training_panel.model_catalog_status.set_state("checking")
    owner.request(context, preferred_model_id=preferred_model_id)


def apply_model_catalog(workspace: LearningWorkspaceCoordinator, result) -> None:
    owner = workspace._model_catalog_refresh
    if result.stale:
        # A context-mismatched terminal may only retire its own checking state.
        # No model/task payload from it is applied to the new context.
        if owner.is_current_request(result.request):
            workspace.training_panel.model_catalog_status.set_state("stale")
        return
    if not owner.matches(result.request):
        return
    if result.error:
        workspace.training_panel.dataset_version_combo.clear()
        # A failed integrity read is never an empty successful catalog or old usable models.
        workspace.training_panel.set_project_models(
            (), active_model_ids={}, current_task_ref=result.request.context.task_ref)
        if not owner.matches(result.request):
            return
        workspace.segmentation_panel.set_proposal_model(None)
        detail = result.error
        if result.activated_model_id:
            detail = QCoreApplication.translate("LearningWorkspaceCoordinator",
                "Основная модель уже изменена, но последующая проверка каталога не завершена: {error}").format(error=result.error)
        if owner.matches(result.request):
            workspace.training_panel.model_catalog_status.set_state("failed", detail)
        return
    catalogs = dict(result.catalogs)
    from ..context_feedback.versions import populate_versions
    populate_versions(workspace.training_panel, result.dataset_versions)
    models = tuple(sorted(
        (model for catalog in catalogs.values() for model in catalog.models),
        key=lambda model: (model.task_ref, model.name.casefold(), model.model_id)))
    workspace.training_panel.set_project_models(
        models,
        active_model_ids={task: catalog.active_model_id for task, catalog in catalogs.items()
                          if catalog.active_model_id is not None},
        current_task_ref=result.request.context.task_ref,
        preferred_model_id=result.request.preferred_model_id,
    )
    if not owner.matches(result.request):
        return
    catalog = catalogs[INSTANCE_SEGMENTATION_TASK_REF]
    active = next((model for model in catalog.models if model.model_id == catalog.active_model_id), None)
    if isinstance(workspace._store, SegmentationDraftStore) and active is not None:
        workspace.segmentation_panel.set_proposal_model(
            active.name, confidence_threshold=active.confidence_threshold)
    else:
        workspace.segmentation_panel.set_proposal_model(None)
    if owner.matches(result.request):
        workspace.training_panel.model_catalog_status.set_state("ready")
