"""Replace Capture with the state owned by the newly loaded project."""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtWidgets import QMessageBox

from screen_selector.capture.domain.project_timeline_recovery import (
    ProjectTimelineRecoveryPlan,
    plan_project_timeline_recovery,
)
from screen_selector.capture.domain.project_timeline_state import (
    ProjectTimelineStateError,
    missing_project_timeline_source_paths,
    read_project_timeline_state,
)
from screen_selector.selector.persistence.project_location import resolve_project_location
from ui_common.non_blocking_dialogs import (
    show_non_blocking_action_message,
    show_non_blocking_message_box,
)

logger = logging.getLogger(__name__)

_DETAIL_PATH_LIMIT = 200
_RESTORE_STATUS_TIMEOUT_MS = 8000



def restore_project_timeline_state(main_window) -> bool:
    """Open replaces timeline; append belongs to explicit media import only."""
    canvas = main_window.canvas_controller
    capture = main_window.screen_capture_widget
    project_path = str(canvas.current_project_file_path or "")
    service = getattr(main_window, "frame_service", None)
    if service is not None and not service.startup_pending:
        service.cancel_pending_capture()
    # Retain the loaded source before clearing the previous project's Capture.
    pixmap = getattr(canvas, "base_pixmap", None)
    source = getattr(canvas, "image_source", None)
    source_metadata = getattr(getattr(source, "context", None), "metadata", {})
    standalone_source = source is not None and not source_metadata.get("preview_timeline_context")
    context_getter = getattr(canvas.data_manager, "get_current_capture_context", None)
    metadata = context_getter() if callable(context_getter) else {}
    try:
        capture.clear_project_timeline()
        # The Canvas keeps the entry path; sidecars belong to its canonical source.
        canonical_path = (
            resolve_project_location(project_path).canonical_path if project_path else None
        )
        state = read_project_timeline_state(canonical_path) if canonical_path else None
        if state is None:
            if pixmap is not None and not pixmap.isNull():
                if not capture.add_initial_frame(pixmap, metadata=metadata):
                    raise ProjectTimelineStateError("project_base_image_capture_rejected")
            return True
        missing_paths = missing_project_timeline_source_paths(state)
        if missing_paths:
            # Recovery drops unavailable frames, so it is offered, never applied
            # by default. Until then the saved sidecar stays untouched and Save
            # keeps refusing the unrestored timeline.
            plan = plan_project_timeline_recovery(state, canonical_path.parent)
            capture.report_project_timeline_restore_failure(
                QCoreApplication.translate("ProjectTimelineStateService", "Источники таймлайна недоступны: {count}").format(count=len(missing_paths))
            )
            _offer_timeline_recovery(main_window, plan, project_path)
            return False
        if not capture.restore_project_timeline_state(state):
            raise ProjectTimelineStateError("project_timeline_restore_rejected")
        # An explicitly empty Capture timeline owns no frames. A standalone
        # canonical Canvas image (for example an Agent attachment) is still
        # valid; only a former timeline preview must be cleared here.
        if state.kind == "empty" and not standalone_source:
            canvas.set_base_image(None)
        message = QCoreApplication.translate(
            "ProjectTimelineStateService", "Загружается таймлайн проекта (кадров: {count})"
        ).format(count=state.frame_count)
        # Capture reports no completion here, so the progress note expires
        # instead of claiming an unfinished load after the frames are ready.
        status_bar = getattr(main_window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(message, _RESTORE_STATUS_TIMEOUT_MS)
        else:
            main_window.update_status_bar(message)
        return True
    except Exception as exc:
        logger.exception("Project timeline restore failed: %s", project_path)
        capture.report_project_timeline_restore_failure(str(exc))
        show_non_blocking_message_box(
            main_window,
            icon=QMessageBox.Icon.Warning,
            title=QCoreApplication.translate("ProjectTimelineStateService", "Ошибка загрузки таймлайна проекта"),
            text=QCoreApplication.translate("ProjectTimelineStateService", "Не удалось восстановить сохранённый таймлайн проекта:\n{error}").format(
                error=exc
            ),
        )
        return False


def _offer_timeline_recovery(main_window, plan: ProjectTimelineRecoveryPlan, project_path: str):
    lines = [QCoreApplication.translate("ProjectTimelineStateService", "Кадров в сохранённом таймлайне: {count}.").format(count=plan.total_frames)]
    if plan.relocated_frames:
        lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Найдено в другом расположении: {count} кадров.").format(
            count=plan.relocated_frames))
        checked = plan.relocated_frames - plan.unchecked_relocated_frames
        if checked:
            lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Перед восстановлением содержимое {count} из них сверяется с записанным SHA-256.").format(count=checked))
        if plan.unchecked_relocated_frames:
            lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Без проверки содержимого, так как хэш не записан: {count} кадров.").format(count=plan.unchecked_relocated_frames))
    if plan.lost_frames:
        lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Недоступно: {lost} кадров. «Восстановить таймлайн» соберёт таймлайн без них: эти кадры будут удалены из таймлайна, а после сохранения проекта — и из сохранённого файла таймлайна.").format(lost=plan.lost_frames))
    else:
        lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Недоступных кадров нет: восстановленный таймлайн сохранит все кадры с новыми путями."))
    lines.append(QCoreApplication.translate("ProjectTimelineStateService", "Пока таймлайн не восстановлен, сохранённый файл таймлайна не меняется, а сохранение проекта недоступно."))
    details = []
    if plan.unavailable:
        details.append(QCoreApplication.translate("ProjectTimelineStateService", "Недоступные источники:"))
        details.extend(item.stored_path for item in plan.unavailable[:_DETAIL_PATH_LIMIT])
        if len(plan.unavailable) > _DETAIL_PATH_LIMIT:
            details.append(QCoreApplication.translate("ProjectTimelineStateService", "…и ещё {count}").format(
                count=len(plan.unavailable) - _DETAIL_PATH_LIMIT))
    if plan.relocations:
        details.append(QCoreApplication.translate("ProjectTimelineStateService", "Новые расположения:"))
        details.extend(f"{old} → {new}" for old, new in plan.relocations)

    dialog = QMessageBox(main_window if _is_widget(main_window) else None)
    dialog.setIcon(QMessageBox.Icon.Warning)
    dialog.setWindowTitle(QCoreApplication.translate("ProjectTimelineStateService", "Ошибка загрузки таймлайна проекта"))
    dialog.setText(QCoreApplication.translate("ProjectTimelineStateService", "Не удалось восстановить сохранённый таймлайн проекта: часть источников недоступна по сохранённым путям."))
    dialog.setInformativeText("\n".join(lines))
    if details:
        dialog.setDetailedText("\n".join(details))
    recover = dialog.addButton(QCoreApplication.translate("ProjectTimelineStateService", "Восстановить таймлайн"), QMessageBox.ButtonRole.AcceptRole)
    close = dialog.addButton(QCoreApplication.translate("ProjectTimelineStateService", "Закрыть"), QMessageBox.ButtonRole.RejectRole)
    dialog.setDefaultButton(close)
    return show_non_blocking_action_message(
        dialog,
        {recover: lambda: start_timeline_recovery(main_window, plan, project_path)},
        owner=main_window,
    )


def start_timeline_recovery(main_window, plan: ProjectTimelineRecoveryPlan, project_path: str) -> bool:
    """Explicit user choice: prove relocated content, then apply the plan."""
    if not _recovery_applicable(main_window, plan, project_path):
        return False
    if not plan.content_checked:
        return _apply_timeline_recovery(main_window, plan, project_path)
    previous = getattr(main_window, "_timeline_recovery_verifier", None)
    if previous is not None and previous.pending:
        return False
    if previous is not None:
        previous.deleteLater()
    from screen_selector.capture.application.timeline_recovery_verification import (
        TimelineRecoveryVerification,
    )
    # One verifier per explicit request: its result belongs to this plan/path.
    verifier = TimelineRecoveryVerification(main_window if isinstance(main_window, QObject) else None)
    verifier.finished.connect(
        lambda checked_plan, mismatches, error: _finish_timeline_recovery(
            main_window, checked_plan, project_path, mismatches, error))
    main_window._timeline_recovery_verifier = verifier
    verifier.start(plan)
    _status(main_window, QCoreApplication.translate("ProjectTimelineStateService", "Проверка перенесённых источников таймлайна по SHA-256: {count}…").format(count=len(plan.content_checked)))
    return True


def _finish_timeline_recovery(main_window, plan, project_path, mismatches, error) -> bool:
    if error or mismatches:
        lines = list(mismatches[:_DETAIL_PATH_LIMIT])
        message = (
            QCoreApplication.translate("ProjectTimelineStateService", "Проверка содержимого прервана: {error}").format(error=error)
            if error else
            QCoreApplication.translate("ProjectTimelineStateService", "Содержимое {count} найденных источников не совпадает с записанным SHA-256.")
            .format(count=len(mismatches))
        )
        show_non_blocking_message_box(
            main_window,
            icon=QMessageBox.Icon.Warning,
            title=QCoreApplication.translate("ProjectTimelineStateService", "Таймлайн не восстановлен"),
            text=message,
            informative_text=QCoreApplication.translate("ProjectTimelineStateService", "Таймлайн и сохранённый файл таймлайна не изменены."),
            detailed_text="\n".join(lines),
        )
        return False
    return _apply_timeline_recovery(main_window, plan, project_path)


def _apply_timeline_recovery(main_window, plan, project_path) -> bool:
    if not _recovery_applicable(main_window, plan, project_path):
        return False
    capture = main_window.screen_capture_widget
    recovered = plan.recovered_state()
    if not capture.restore_project_timeline_state(recovered):
        show_non_blocking_message_box(
            main_window,
            icon=QMessageBox.Icon.Warning,
            title=QCoreApplication.translate("ProjectTimelineStateService", "Таймлайн не восстановлен"),
            text=QCoreApplication.translate("ProjectTimelineStateService", "Захват отклонил восстановленный таймлайн. Сохранённый файл таймлайна не изменён."),
        )
        return False
    mark_dirty = getattr(main_window, "mark_dirty", None)
    if callable(mark_dirty):
        mark_dirty()
    _status(main_window, QCoreApplication.translate("ProjectTimelineStateService", "Таймлайн восстановлен: {kept} из {total} кадров, удалено {lost}. Сохраните проект, чтобы записать новый таймлайн.").format(kept=recovered.frame_count, total=plan.total_frames, lost=plan.lost_frames))
    return True


def _recovery_applicable(main_window, plan: ProjectTimelineRecoveryPlan, project_path: str) -> bool:
    """The same project is open, its timeline is still unrestored and the sidecar unchanged."""
    reason = ""
    canvas = main_window.canvas_controller
    capture = main_window.screen_capture_widget
    if str(canvas.current_project_file_path or "") != project_path:
        reason = QCoreApplication.translate("ProjectTimelineStateService", "открыт другой проект")
    elif not _timeline_unrestored(capture):
        reason = QCoreApplication.translate("ProjectTimelineStateService", "таймлайн уже заменён")
    else:
        try:
            canonical = resolve_project_location(project_path).canonical_path
            current = read_project_timeline_state(canonical)
        except Exception as exc:
            current, reason = None, str(exc)
        if not reason and not _same_saved_state(current, plan.state):
            reason = QCoreApplication.translate("ProjectTimelineStateService", "файл таймлайна изменился")
    if reason:
        show_non_blocking_message_box(
            main_window,
            icon=QMessageBox.Icon.Information,
            title=QCoreApplication.translate("ProjectTimelineStateService", "Восстановление таймлайна отменено"),
            text=QCoreApplication.translate("ProjectTimelineStateService", "Восстановление таймлайна отменено: {reason}.").format(reason=reason),
        )
        return False
    return True


def _timeline_unrestored(capture) -> bool:
    if getattr(capture, "has_pending_media_import", lambda: False)():
        return False
    try:
        capture.get_project_timeline_state()
    except RuntimeError:
        return True
    return False


def _same_saved_state(current, planned) -> bool:
    if current is None:
        return False

    def identity(state):
        return (state.kind, state.timeline_id, state.timeline_revision, state.frame_count,
                tuple((source.clip_id, source.path) for source in state.sources))

    return identity(current) == identity(planned)


def _status(main_window, text: str) -> None:
    update = getattr(main_window, "update_status_bar", None)
    if callable(update):
        update(text)


def _is_widget(value) -> bool:
    from PySide6.QtWidgets import QWidget
    return isinstance(value, QWidget)
