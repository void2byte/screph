"""Media import.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from learning_data import ClassificationDraftStore

from ..capture_import import (
    CaptureImportPlan,
    materialize_capture_import,
    prepare_capture_import,
)
from ..capture_import_dialog import CaptureImportDialog
from ..folder_import import (
    ImageImportPlan,
    materialize_image_import,
    plan_folder_import,
    plan_image_file_import,
    supported_image_extensions,
)

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def choose_import_folder(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    if (
        workspace._training_data_locked()
        or workspace._store is None
        or workspace._job_controller.is_running
    ):
        return
    folder = QFileDialog.getExistingDirectory(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Папка с изображениями",
        ),
    )
    if not folder:
        return
    try:
        workspace._require_dataset_mutation("dataset.import.folder", context=mutation_context)
    except ValueError as error:
        workspace._show_operation_failure(str(error))
        return
    classes = tuple(
        (item.name, item.class_id) for item in workspace._store.list_classes()
    )
    database = str(workspace._store.database_path)
    draft_id = workspace._store.draft_id
    workspace.dataset_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Анализируем изображения…",
    ))
    workspace._job_kind = "import-plan"
    try:
        workspace._job_controller.start(
            "learning.folder_import.plan",
            lambda _request, token: workspace._plan_import_job(
                folder,
                database,
                draft_id,
                classes,
                token,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception as error:
        workspace.dataset_panel.set_busy(False)
        workspace._job_kind = ""
        workspace._show_operation_failure(str(error))


def choose_import_files(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    if (
        workspace._training_data_locked()
        or workspace._store is None
        or workspace._job_controller.is_running
    ):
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
            "Добавить изображения",
        ),
        "",
        image_filter,
    )
    if not files:
        return
    try:
        workspace._require_dataset_mutation("dataset.import.files", context=mutation_context)
    except ValueError as error:
        workspace._show_operation_failure(str(error))
        return
    classes = tuple(
        (item.name, item.class_id) for item in workspace._store.list_classes()
    )
    database = str(workspace._store.database_path)
    draft_id = workspace._store.draft_id
    workspace.dataset_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Анализируем изображения…",
    ))
    workspace._job_kind = "import-plan"
    try:
        workspace._job_controller.start(
            "learning.image_import.plan_files",
            lambda _request, token: workspace._plan_file_import_job(
                tuple(files),
                database,
                draft_id,
                classes,
                token,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception as error:
        workspace.dataset_panel.set_busy(False)
        workspace._job_kind = ""
        workspace._show_operation_failure(str(error))


def choose_capture_timeline_frames(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    if workspace._training_data_locked():
        return
    if workspace._job_controller.is_running:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Дождитесь завершения текущей операции.",
            )
        )
        return
    if workspace._store is None:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сначала создайте или откройте датасет.",
            )
        )
        return
    capture = getattr(workspace._main_window, "screen_capture_widget", None)
    if capture is None:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Capture недоступен в текущем окне.",
            )
        )
        return
    if bool(capture.is_recording()):
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Остановите запись Capture перед фиксацией кадров.",
            )
        )
        return
    frame_count = int(capture.get_frame_count() or 0)
    if frame_count < 1:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "В Capture/Timeline пока нет кадров.",
            )
        )
        return
    selected_ranges = tuple(capture.get_selected_timeline_frame_ranges())
    dialog = CaptureImportDialog(
        frame_count=frame_count,
        current_frame=int(capture.get_current_frame_number() or 0),
        selected_ranges=selected_ranges,
        parent=workspace._main_window,
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    try:
        workspace._require_dataset_mutation("dataset.import.capture_timeline", context=mutation_context)
    except ValueError as error:
        workspace._show_operation_failure(str(error))
        return
    selection = dialog.selection()
    database = str(workspace._store.database_path)
    draft_id = workspace._store.draft_id
    source_service = capture.temporal_source_service
    workspace.dataset_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Проверяем кадры Capture/Timeline…",
    ))
    workspace._job_kind = "capture-import-plan"
    try:
        workspace._job_controller.start(
            "learning.capture_import.plan",
            lambda _request, token: prepare_capture_import(
                source_service,
                selection.ranges,
                stride=selection.stride,
                draft_database_path=database,
                expected_draft_id=draft_id,
                checkpoint=token.checkpoint,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception as error:
        workspace.dataset_panel.set_busy(False)
        workspace._job_kind = ""
        workspace._show_operation_failure(str(error))


def confirm_capture_import(
    workspace: LearningWorkspaceCoordinator, plan: CaptureImportPlan
) -> bool:
    if not plan.frames:
        plan.close()
        notifications.information(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Новых кадров нет",
            ),
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Выбранные кадры уже есть в датасете, совпадают между "
                "собой или не были прочитаны.",
            ),
        )
        return False
    text = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Выбрано по sampling: {selected}\n"
        "Будет добавлено: {frames}\n"
        "Точных дубликатов пропущено: {duplicates}\n"
        "Кадров с ошибками: {issues}\n\n"
        "Кадры станут независимыми копиями датасета. Capture/Timeline "
        "не будет менять их после импорта. Продолжить?",
    ).format(
        selected=plan.selected_frame_count,
        frames=len(plan.frames),
        duplicates=plan.duplicate_count,
        issues=len(plan.issues),
    )
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Проверка кадров Capture/Timeline",
        ),
        text,
    )
    if answer != QMessageBox.StandardButton.Yes:
        plan.close()
        return False
    return True


def start_capture_materialization(
    workspace: LearningWorkspaceCoordinator, plan: CaptureImportPlan
) -> None:
    workspace._require_dataset_mutation()
    if workspace._artifacts is None or workspace._store is None:
        plan.close()
        return
    dataset_token = workspace._store.draft_id.split(":", 1)[-1]
    artifact_root = str(workspace._artifacts.root_dir)
    if plan.dataset_id != workspace._store.draft_id:
        plan.close()
        raise ValueError(QCoreApplication.translate("LearningWorkspaceCoordinator", "Capture import destination changed"))
    workspace._pending_capture_import_context = workspace._dataset_mutation_context()
    workspace._pending_capture_import_plan = plan
    workspace._job_kind = "capture-import-materialize"
    workspace.dataset_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Копируем кадры в датасет…",
    ))
    try:
        workspace._job_controller.start(
            "learning.capture_import.materialize",
            lambda _request, token: materialize_capture_import(
                plan,
                artifact_root=artifact_root,
                dataset_token=dataset_token,
                checkpoint=token.checkpoint,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception:
        workspace._pending_capture_import_plan = None
        plan.close()
        raise


def plan_import_job(folder, database, draft_id, classes, token):
    token.checkpoint()
    result = plan_folder_import(
        folder,
        draft_database_path=database,
        draft_id=draft_id,
        existing_classes=classes,
    )
    token.checkpoint()
    return result


def plan_file_import_job(files, database, draft_id, classes, token):
    token.checkpoint()
    result = plan_image_file_import(
        files,
        draft_database_path=database,
        draft_id=draft_id,
        existing_classes=classes,
    )
    token.checkpoint()
    return result


def confirm_import(
    workspace: LearningWorkspaceCoordinator, plan: ImageImportPlan
) -> bool:
    if not plan.images:
        notifications.information(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Новых изображений нет",
            ),
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Все найденные изображения уже есть в датасете или не читаются.",
            ),
        )
        return False
    text = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Будет добавлено: {images}\nНовых классов из папок: {classes}\n"
        "Дубликатов пропущено: {duplicates}\nФайлов с ошибками: {rejections}\n\n"
        "Продолжить импорт?",
    ).format(
        images=len(plan.images),
        classes=len(plan.new_classes),
        duplicates=plan.duplicate_count,
        rejections=len(plan.rejections),
    )
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Проверка импорта",
        ),
        text,
    )
    return answer == QMessageBox.StandardButton.Yes


def start_materialization(
    workspace: LearningWorkspaceCoordinator, plan: ImageImportPlan
) -> None:
    workspace._require_dataset_mutation()
    if workspace._artifacts is None or workspace._store is None:
        return
    dataset_token = workspace._store.draft_id.split(":", 1)[-1]
    artifact_root = str(workspace._artifacts.root_dir)
    assign_initial_classes = isinstance(
        workspace._store,
        ClassificationDraftStore,
    )
    workspace._pending_import_context = workspace._dataset_mutation_context()
    workspace._pending_import_plan = plan
    workspace._job_kind = "import-materialize"
    workspace.dataset_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Копируем изображения в датасет…",
    ))
    workspace._job_controller.start(
        "learning.folder_import.materialize",
        lambda _request, token: workspace._materialize_import_job(
            plan,
            artifact_root,
            dataset_token,
            assign_initial_classes,
            token,
        ),
        context_revision=workspace._job_context_revision(),
    )


def materialize_import_job(
    plan,
    artifact_root,
    dataset_token,
    assign_initial_classes,
    token,
):
    token.checkpoint()
    result = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token=dataset_token,
        assign_initial_classes=assign_initial_classes,
    )
    token.checkpoint()
    return result
