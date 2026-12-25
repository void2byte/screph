from __future__ import annotations

from ui_common import notifications

import logging
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget
from shiboken6 import isValid

from screen_selector.selector.application import (
    project_diagnostics_service,
)

from .dialog import ProjectManagerDialog
from .history_store import ProjectHistoryStore, ProjectHistoryStoreError
from .library import ProjectLibrary

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)


class ProjectOpenRequest(Enum):
    """What an interactive request to open a project has led to so far."""

    OPENED = "opened"
    ASKED = "asked"  # The question is on screen; opening follows the answer.
    NOT_OPENED = "not_opened"  # Blocked, failed or another question is pending.


def open_project_manager(
    handler: "MainWindowActionHandler",
    *,
    default_project_dir: str,
    browse_dir: str = "",
) -> ProjectManagerDialog:
    window = handler.main_window_ref
    current = window.findChild(ProjectManagerDialog, "selectorProjectManager")
    if current is not None and current.isVisible():
        if browse_dir:
            current.browse_directory(browse_dir)
        current.raise_()
        current.activateWindow()
        return current
    dialog = ProjectManagerDialog(
        default_project_dir=default_project_dir,
        library=project_library(handler),
        history_store=ProjectHistoryStore(),
        parent=handler.main_window_ref,
    )
    dialog.setObjectName("selectorProjectManager")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    learning_workspace = getattr(handler.main_window_ref, "learning_workspace", None)
    project_operation_blocker = getattr(
        learning_workspace,
        "project_operation_blocker",
        None,
    )
    dialog.set_operation_handlers(
        open_project=lambda path: request_project_open(
            handler,
            path,
            parent=dialog,
            opened_after_answer=lambda: isValid(dialog) and dialog.accept(),
        ) is ProjectOpenRequest.OPENED,
        save_project=lambda path: save_current_project_to_path(handler, path),
        project_operation_blocker=(
            project_operation_blocker if callable(project_operation_blocker) else None
        ),
    )
    from ui_common.non_blocking_dialogs import show_non_blocking_dialog

    show_non_blocking_dialog(dialog)
    if browse_dir:
        dialog.browse_directory(browse_dir)
    return dialog


def project_library(handler: "MainWindowActionHandler") -> ProjectLibrary:
    """Capture configured locations on the GUI thread, without scanning files."""
    from screen_selector.selector.application.project_save_flow_service import (
        recovery_file,
    )

    settings = handler.main_window_ref.settings_manager
    workspace_root = str(settings.get_setting("codegen.project_dir", "", str) or "")
    return ProjectLibrary(
        handler.default_save_dir, workspace_root, recovery_file(handler))


def choose_project_file(handler: "MainWindowActionHandler") -> None:
    path, _ = QFileDialog.getOpenFileName(
        handler.main_window_ref,
        QCoreApplication.translate("ProjectIoService", "Открыть проект"),
        handler.default_save_dir,
        QCoreApplication.translate("ProjectIoService", "Файлы проекта (*.json)"))
    if path:
        request_project_open(handler, path)


def request_project_open(
    handler: "MainWindowActionHandler",
    path: str,
    *,
    parent: QWidget | None = None,
    notify: Callable[[str, str], object] | None = None,
    admitted: Callable[[], bool] = lambda: True,
    opened_after_answer: Callable[[], object] | None = None,
) -> ProjectOpenRequest:
    """Open a project on the user's request, asking about unsaved work first.

    Every interactive entry point comes here. The question is asynchronous: the
    call returns ``ASKED`` and the project opens after the answer, provided the
    open document is still the one the user was asked about.

    ``parent`` is the dialog the request came from, ``notify`` replaces the
    message box that explains a refusal, ``admitted`` adds the caller's own
    condition, and ``opened_after_answer`` runs once an asked project is open.
    """
    window = handler.main_window_ref
    pending = getattr(window, "_project_open_question", None)
    if pending is not None and isValid(pending):
        pending.raise_()
        pending.activateWindow()
        return ProjectOpenRequest.NOT_OPENED

    def owner() -> QWidget:
        return parent if parent is not None and isValid(parent) else window

    def can_replace() -> bool:
        if (
            not isValid(window)
            or getattr(window, "_selector_close_accepted", False)
            or not admitted()
        ):
            return False
        reason = _project_replacement_blocker(window, path)
        if reason:
            title = QCoreApplication.translate("ProjectIoService", "Проект занят")
            if notify is None:
                notifications.warning(owner(), title, reason)
            else:
                notify(title, reason)
        return not reason

    if not can_replace():
        return ProjectOpenRequest.NOT_OPENED

    from screen_selector.selector.application.project_save_flow_service import (
        has_unsaved_work,
    )

    if not has_unsaved_work(handler):
        opened = open_project_path(handler, path)
        return ProjectOpenRequest.OPENED if opened else ProjectOpenRequest.NOT_OPENED

    asked_about = _open_document_identity(window)

    def same_document() -> bool:
        return can_replace() and _open_document_identity(window) == asked_about

    def answered(response: int) -> None:
        window._project_open_question = None
        if response not in {
            QMessageBox.StandardButton.Save,
            QMessageBox.StandardButton.Discard,
        } or not same_document():
            return
        if response == QMessageBox.StandardButton.Save and (
            # A restored autosave stays clean even when its save was cancelled.
            not window.save_project_for_update()
            or not same_document()
            or has_unsaved_work(handler)
        ):
            return
        if open_project_path(handler, path) and opened_after_answer is not None:
            opened_after_answer()

    question = _unsaved_work_question(
        owner(), never_saved=not window.has_unsaved_project_changes()
    )
    window._project_open_question = question
    question.finished.connect(answered)
    question.open()  # Window-modal without a nested event loop.
    return ProjectOpenRequest.ASKED


def _project_replacement_blocker(window, path: str) -> str:
    """Why the open project cannot be replaced right now, or an empty string."""
    if window.recording_state().value in {"starting", "recording", "paused", "stopping"}:
        return QCoreApplication.translate(
            "ProjectIoService", "Остановите запись перед открытием другого проекта."
        )
    capture = getattr(window, "screen_capture_widget", None)
    if capture is not None and capture.is_media_import_pending():
        return QCoreApplication.translate(
            "ProjectIoService", "Дождитесь завершения импорта."
        )
    learning = getattr(window, "learning_workspace", None)
    blocker = getattr(learning, "project_operation_blocker", None)
    return str(blocker("open", path) or "") if callable(blocker) else ""


def _open_document_identity(window) -> tuple:
    canvas = window.canvas_controller
    data = getattr(canvas, "data_manager", None)
    return (
        id(canvas),
        id(data),
        getattr(data, "current_project_id", None),
        getattr(canvas, "_project_generation", None),
    )


def _unsaved_work_question(parent: QWidget, *, never_saved: bool) -> QMessageBox:
    question = QMessageBox(parent)
    question.setObjectName("projectOpenDecision")
    question.setOption(QMessageBox.Option.DontUseNativeDialog, True)
    question.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    question.setIcon(QMessageBox.Icon.Question)
    question.setWindowTitle(
        QCoreApplication.translate("ProjectIoService", "Открыть другой проект")
    )
    question.setText(
        QCoreApplication.translate(
            "ProjectIoService",
            "Сохранить текущую работу как проект перед открытием другого?",
        )
        if never_saved
        else QCoreApplication.translate(
            "ProjectIoService",
            "Сохранить изменения текущего проекта перед открытием другого?",
        )
    )
    buttons = QMessageBox.StandardButton
    question.setStandardButtons(buttons.Save | buttons.Discard | buttons.Cancel)
    question.button(buttons.Save).setText(
        QCoreApplication.translate("ProjectIoService", "Сохранить")
    )
    question.button(buttons.Discard).setText(
        QCoreApplication.translate("ProjectIoService", "Не сохранять")
    )
    question.button(buttons.Cancel).setText(
        QCoreApplication.translate("ProjectIoService", "Отмена")
    )
    question.setDefaultButton(buttons.Cancel)
    return question


def open_project_path(
    handler: "MainWindowActionHandler",
    path: str,
    *,
    history_store: ProjectHistoryStore | None = None,
) -> bool:
    """Replace the open document at once; ``request_project_open`` asks first."""
    file_path = str(path or "").strip()
    if not file_path:
        logger.error("Project open requested with empty path.")
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectIoService", "Ошибка"),
            QCoreApplication.translate("ProjectIoService", "Путь проекта пуст."),
        )
        return False
    try:
        success = handler.main_window_ref.canvas_controller.load_project(file_path)
        if not success:
            _show_load_failure(handler, file_path)
            return False
    except Exception as exc:
        logger.error("Error while opening the project: %s", exc, exc_info=True)
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectIoService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectIoService", "Не удалось открыть проект: {error}"
            ).format(error=exc),
            help_topic="project_open",
        )
        return False
    # The canonical replacement already committed. Projection failures must
    # neither report a failed open nor restore the previous document authority.
    projection_failed = False
    for project in (
        lambda: _update_after_open(handler, file_path),
        lambda: _record_opened(handler, file_path, history_store or ProjectHistoryStore()),
    ):
        try:
            project()
        except Exception:
            projection_failed = True
            logger.exception("Project opened, but its UI/history projection failed")
    if projection_failed:
        try:
            notifications.warning(
                handler.main_window_ref,
                QCoreApplication.translate("ProjectIoService", "Проект открыт"),
                QCoreApplication.translate(
                    "ProjectIoService", "Проект открыт, но состояние интерфейса обновлено не полностью. Подробности записаны в лог."
                ),
            )
        except Exception:
            logger.exception("Failed to show project-open projection warning")
    return True


def save_current_project_to_path(handler: "MainWindowActionHandler", path: str) -> bool:
    file_path = str(path or "").strip()
    if not file_path:
        logger.error("Project save requested with empty path.")
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectIoService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectIoService", "Путь сохранения проекта пуст."
            ),
        )
        return False
    from screen_selector.selector.application.project_save_flow_service import (
        save_with_current_profile,
    )
    from screen_selector.selector.persistence.project_location import (
        resolve_project_location,
    )

    target = Path(file_path)
    project_name = target.stem
    if target.is_file():
        location = resolve_project_location(target)
        target = location.workspace_root / location.canonical_path.name
        project_name = location.project_name
    return save_with_current_profile(
        handler,
        default_project_dir=str(target.parent),
        default_project_name=target.stem,
        destination=(str(target.parent), project_name, str(target)),
    )


def _show_load_failure(handler: "MainWindowActionHandler", file_path: str) -> None:
    data_manager = getattr(
        handler.main_window_ref.canvas_controller,
        "data_manager",
        None,
    )
    report = (
        data_manager.get_current_load_report()
        if data_manager and hasattr(data_manager, "get_current_load_report")
        else {}
    )
    details = project_diagnostics_service.build_load_diagnostics_text(report)
    logger.error("Failed to open project: %s. %s", file_path, details)
    notifications.critical(
        handler.main_window_ref,
        QCoreApplication.translate("ProjectIoService", "Ошибка"),
        QCoreApplication.translate(
            "ProjectIoService", "Не удалось открыть проект: {file_path}\n\n{details}"
        ).format(
            file_path=file_path,
            details=details,
        ),
        help_topic="project_open",
    )


def _update_after_open(handler: "MainWindowActionHandler", file_path: str) -> None:
    controller = handler.main_window_ref.canvas_controller
    data_manager = getattr(controller, "data_manager", None)
    load_report = (
        data_manager.get_current_load_report()
        if data_manager and hasattr(data_manager, "get_current_load_report")
        else {}
    )
    saved_diagnostics = (
        data_manager.get_current_save_diagnostics()
        if data_manager and hasattr(data_manager, "get_current_save_diagnostics")
        else {}
    )
    diagnostics_summary = (
        project_diagnostics_service.build_project_open_diagnostics_summary(
            load_report,
            saved_diagnostics,
        )
    )
    project_diagnostics_service.update_info_panel_diagnostics(
        handler.main_window_ref,
        project_diagnostics_service.build_project_open_diagnostics_text(
            load_report,
            saved_diagnostics,
        ),
        summary=diagnostics_summary,
    )
    handler.main_window_ref.update_status_bar(
        project_diagnostics_service.build_status_message(
            QCoreApplication.translate(
                "ProjectIoService", "Проект открыт: {file_path}"
            ).format(file_path=file_path),
            diagnostics_summary,
        )
    )
    handler.main_window_ref.mark_clean()
    handler.main_window_ref.refresh_project_identity()
    logger.info("Project opened through Project Manager: %s", file_path)


def _record_opened(
    handler: "MainWindowActionHandler",
    file_path: str,
    history_store: ProjectHistoryStore,
) -> None:
    from screen_selector.selector.application.project_save_flow_service import (
        is_recovery_document,
    )

    window = handler.main_window_ref
    if is_recovery_document(handler, file_path):
        return  # The next work replaces the recovery copy; it is not a project.
    try:
        history_store.record_project(
            file_path,
            getattr(window.canvas_controller, "current_project_name", ""),
            source="open",
        )
    except ProjectHistoryStoreError as exc:
        logger.error("Failed to update the project history: %s", exc, exc_info=True)
        notifications.critical(
            window,
            QCoreApplication.translate("ProjectIoService", "Ошибка истории проектов"),
            str(exc),
        )
