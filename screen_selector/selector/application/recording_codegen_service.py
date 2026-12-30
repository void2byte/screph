"""Explicit recording-to-code command composed with the existing handoff jobs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog

from . import code_tool_service
from .handoff_jobs import handoff_jobs
from .mode_feature_profiles import selector_capability_allowed_for_owner
from .selector_mode import SelectorCapability
from screen_selector.selector.persistence.project_location import resolve_code_project_location



def _project_file_state(path: Path) -> tuple | None:
    """Cheap revision signal for the inspector's GUI-thread lifetime guard."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _report(handler, status, code, message, details=""):
    code_tool_service._publish_dispatch_result(handler, code_tool_service.CodeToolDispatchResult(
        status=status, code=code, message=message, details=details,
    ))


def _windows_ui_automation_allowed(handler, *, context: str) -> bool:
    return selector_capability_allowed_for_owner(
        getattr(handler, "main_window_ref", None),
        SelectorCapability.WINDOWS_UI_AUTOMATION,
        context=context,
    )


def _report_mode_disabled(handler) -> None:
    _report(
        handler,
        "blocked",
        "windows_ui_automation_mode_disabled",
        QCoreApplication.translate('RecordingCodegenService',
            "Код по записи с контекстом Windows UI доступен только в общем режиме "
            "и режиме автоматизации GUI."
        ),
    )


def choose_recording_for_codegen(handler) -> None:
    if not _windows_ui_automation_allowed(
        handler,
        context="RecordingCodegenService.choose",
    ):
        _report_mode_disabled(handler)
        return
    window = handler.main_window_ref
    canvas = getattr(window, "canvas_controller", None)
    project_path = str(getattr(canvas, "current_project_file_path", "") or "")
    project_epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    try:
        if not project_path:
            raise ValueError("No saved project")
        location = resolve_code_project_location(Path(project_path))
        if not location.canonical_path.is_file():
            raise ValueError("No saved canonical project")
    except (OSError, ValueError):
        _report(handler, "failed", "project_required",
                QCoreApplication.translate('RecordingCodegenService', "Сначала сохраните проект, для которого нужно создать код по записи."))
        return
    if getattr(handler, "_recording_codegen_pending", False):
        _report(handler, "skipped", "dispatch_busy", QCoreApplication.translate('RecordingCodegenService', "Контекст записи уже подготавливается."))
        return
    capture = getattr(window, "screen_capture_widget", None)
    current_dir = capture.get_action_cv_recording_dir() if capture is not None else ""
    project_revision = code_tool_service._path_revision_token(location.canonical_path)
    directory = QFileDialog.getExistingDirectory(
        window, QCoreApplication.translate('RecordingCodegenService', "Выберите папку завершённой записи действий"), str(current_dir or ""),
    )
    if not directory:
        return
    if (str(getattr(window.canvas_controller, "current_project_file_path", "") or "") != project_path
            or int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) != project_epoch
            or code_tool_service._path_revision_token(location.canonical_path) != project_revision):
        _report(handler, "failed", "project_changed", QCoreApplication.translate('RecordingCodegenService', "Проект изменился во время выбора записи. Повторите команду."))
        return
    if not _windows_ui_automation_allowed(
        handler,
        context="RecordingCodegenService.choose_after_dialog",
    ):
        _report_mode_disabled(handler)
        return
    capture = getattr(window, "screen_capture_widget", None)
    current_dir = capture.get_action_cv_recording_dir() if capture is not None else ""
    if (current_dir and Path(directory).resolve() == Path(current_dir).resolve()
            and capture.is_recording()):
        _report(handler, "failed", "recording_active", QCoreApplication.translate('RecordingCodegenService', "Остановите запись перед передачей кодовому агенту."))
        return
    prepare_recording_codegen(handler, Path(directory), location)


def prepare_recording_codegen(handler, recording_dir: Path, location) -> None:
    """Freeze permitted bytes in a worker; GUI/dispatch remains on its owner thread."""
    if not _windows_ui_automation_allowed(
        handler,
        context="RecordingCodegenService.prepare",
    ):
        _report_mode_disabled(handler)
        return
    mode = code_tool_service._get_configured_code_tool_mode(handler)
    if not mode or mode == "none":
        code_tool_service._publish_dispatch_result(
            handler, code_tool_service._unavailable_code_tool_result(mode),
        )
        return
    from ide_interaction.agent_handoff_v2.capture_resources import build_recording_delivery_resources

    canonical = location.canonical_path
    workspace = location.workspace_root
    epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    revision = code_tool_service._path_revision_token(canonical)
    file_state = _project_file_state(canonical)
    jobs = handoff_jobs(handler.main_window_ref)
    handler._recording_codegen_pending = True

    def current():
        return (file_state is not None
                and not bool(getattr(handler.main_window_ref, "_selector_close_accepted", False))
                and int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) == epoch
                and not bool(getattr(handler, "_code_tool_handoff_transition_suspended", False))
                and _project_file_state(canonical) == file_state
                and code_tool_service._get_configured_code_tool_mode(handler) == mode
                and _windows_ui_automation_allowed(
                    handler,
                    context="RecordingCodegenService.dispatch",
                ))

    def execute(_request, token):
        token.checkpoint()
        if code_tool_service._path_revision_token(canonical) != revision:
            raise ValueError("Project changed before recording preparation")
        resources = build_recording_delivery_resources(recording_dir)
        token.checkpoint()
        if code_tool_service._path_revision_token(canonical) != revision:
            raise ValueError("Project changed during recording preparation")
        return resources

    def validate_dispatch():
        # Hash only at the explicit dispatch boundary, never on every UI poll.
        return current() and code_tool_service._path_revision_token(canonical) == revision

    def finished(result):
        if not current():
            handler._recording_codegen_pending = False
            return
        if not result.ok:
            handler._recording_codegen_pending = False
            _report(handler, "failed", "recording_context_unavailable",
                    QCoreApplication.translate('RecordingCodegenService', "Не удалось подготовить контекст записи. Проверьте разрешение экспорта агенту; для старого формата создайте новую запись."),
                    result.error.message if result.error else "")
            return
        from .recording_ui_inspection import open_recording_inspection

        try:
            open_recording_inspection(handler, tuple(result.value), canonical=canonical,
                                      workspace=workspace, current=current,
                                      validate_dispatch=validate_dispatch)
        except Exception:
            handler._recording_codegen_pending = False
            raise

    _report(handler, "preparing", "recording_context_preparing", QCoreApplication.translate('RecordingCodegenService', "Подготовка контекста записи для кодового агента…"))
    try:
        jobs.submit(handler, execute, finished, current=current, timeout=30)
    except Exception:
        handler._recording_codegen_pending = False
        raise
