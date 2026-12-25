from __future__ import annotations

from ui_common import notifications

import logging
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox
from screen_selector.capture.domain.project_timeline_state import normalize_project_timeline_state

logger = logging.getLogger(__name__)


NEW_PROJECT_DECISION_SAVE = "save"
NEW_PROJECT_DECISION_DISCARD = "discard"
NEW_PROJECT_DECISION_CANCEL = "cancel"


class NewProjectAdmissionError(ValueError):
    """A current owner guard revoked the requested transition before reset."""


@dataclass(frozen=True)
class NewProjectResult:
    status: str
    committed: bool | None = False
    error_code: str = ""
    reset_started: bool = False


def new_project_in_progress(window) -> bool:
    return bool(getattr(window, "_new_project_transition_active", False))


def _is_non_empty_mapping(value: object) -> bool:
    return isinstance(value, dict) and bool(value)


def _is_non_empty_sequence(value: object) -> bool:
    return isinstance(value, (list, tuple, set)) and bool(value)


def project_timeline_has_content(main_window) -> bool:
    capture_widget = getattr(main_window, "screen_capture_widget", None)
    if capture_widget is None:
        return False

    state_getter = getattr(capture_widget, "get_project_timeline_state", None)
    if callable(state_getter):
        try:
            state = normalize_project_timeline_state(state_getter())
            if state is not None and state.kind != "empty":
                return True
        except Exception:
            logger.exception(
                "Failed to inspect capture project timeline before new project."
            )
            return True

    frame_count_getter = getattr(capture_widget, "get_frame_count", None)
    if callable(frame_count_getter):
        try:
            return int(frame_count_getter() or 0) > 0
        except Exception:
            logger.exception(
                "Failed to inspect capture frame count before new project."
            )
            return True
    return False


def project_has_content(main_window) -> bool:
    """Return True when the current selector project contains user data."""
    canvas = getattr(main_window, "canvas_controller", None)
    selection_manager = getattr(main_window, "selection_manager", None)

    if project_timeline_has_content(main_window):
        return True

    elements: object = None
    elements_getter = getattr(selection_manager, "get_all_elements_flat", None)
    if callable(elements_getter):
        try:
            elements = elements_getter()
        except Exception:
            logger.exception(
                "Failed to inspect selector elements before new project."
            )
            elements = None
    if not elements and selection_manager is not None:
        elements = getattr(selection_manager, "elements", None)
    if _is_non_empty_sequence(elements) or _is_non_empty_mapping(elements):
        return True

    if canvas is None:
        return False

    calibration = getattr(canvas, "camera_calibration_project_service", None)
    if calibration is not None and (calibration.library.profiles or calibration.library.bindings or calibration.library.advanced_artifacts):
        return True

    for attr_name in ("features_map", "feature_matches_map", "edges_map"):
        try:
            if _is_non_empty_mapping(getattr(canvas, attr_name, None)):
                return True
        except Exception:
            logger.exception(
                "Failed to inspect selector %s before new project.",
                attr_name,
            )
            return True

    modules_getter = getattr(canvas, "tree_modules_for_project", None)
    try:
        tree_modules = (
            modules_getter()
            if callable(modules_getter)
            else getattr(canvas, "tree_modules_registry", None)
        )
    except Exception:
        logger.exception("Failed to inspect tree modules before new project.")
        return True
    return _is_non_empty_sequence(tree_modules)


def _prompt_new_project_decision(handler) -> str:
    box = QMessageBox(handler.main_window_ref)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(
        QCoreApplication.translate("ProjectLifecycleService", "Новый проект")
    )
    box.setText(
        QCoreApplication.translate(
            "ProjectLifecycleService",
            "Текущий проект содержит данные или несохранённые изменения. "
            "Что сделать перед созданием нового проекта?",
        )
    )
    informative_text = QCoreApplication.translate(
            "ProjectLifecycleService",
            "Можно сохранить проект, продолжить без сохранения или отменить "
            "создание нового проекта.",
        )
    selection_handoff = getattr(
        handler.main_window_ref,
        "selection_ide_handoff_service",
        None,
    )
    pending_count = int(
        getattr(selection_handoff, "pending_unmaterialized_count", 0) or 0
    )
    if pending_count:
        informative_text += "\n\n" + QCoreApplication.translate(
            "ProjectLifecycleService",
            "Ещё не переданы в IDE области: {count}. Переход отменит эти "
            "in-memory попытки; Cancel сохранит их в текущем проекте.",
        ).format(count=pending_count)
    box.setInformativeText(informative_text)
    save_button = box.addButton(
        QCoreApplication.translate(
            "ProjectLifecycleService",
            "Сохранить проект",
        ),
        QMessageBox.ButtonRole.AcceptRole,
    )
    discard_button = box.addButton(
        QCoreApplication.translate(
            "ProjectLifecycleService",
            "Продолжить без сохранения",
        ),
        QMessageBox.ButtonRole.DestructiveRole,
    )
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked == save_button:
        return NEW_PROJECT_DECISION_SAVE
    if clicked == discard_button:
        return NEW_PROJECT_DECISION_DISCARD
    return NEW_PROJECT_DECISION_CANCEL


def _save_before_new_project(handler) -> bool:
    saver = getattr(handler, "save_elements", None)
    if not callable(saver):
        logger.error(
            "New project aborted: action handler has no save_elements()."
        )
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Новый проект",
            ),
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Нельзя сохранить текущий проект: обработчик сохранения "
                "недоступен.",
            ),
        )
        return False
    saved = bool(saver())
    if not saved:
        logger.info(
            "New project aborted because saving was cancelled or failed."
        )
        return False
    return True


def _show_new_project_reset_error(handler, message: str, *, detail: str = "") -> None:
    logger.error(
        "New project reset failed: %s%s",
        message,
        f" detail={detail}" if detail else "",
    )
    status = getattr(handler.main_window_ref, "update_status_bar", None)
    if callable(status):
        status(
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Не удалось полностью очистить текущий проект.",
            )
        )
    try:
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Очистка проекта",
            ),
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Сброс проекта остановлен из-за ошибки. Проверьте текущее "
                "состояние перед продолжением работы. Подробности записаны в лог.",
            ),
        )
    except Exception:
        logger.exception("Failed to show new project reset error dialog.")


def _show_new_project_autosave_error(
    handler,
    message: str,
    *,
    path: str = "",
    detail: str = "",
) -> None:
    logger.error(
        "New project autosave failed: %s%s%s",
        message,
        f" path={path}" if path else "",
        f" detail={detail}" if detail else "",
    )
    status = getattr(handler.main_window_ref, "update_status_bar", None)
    if callable(status):
        status(
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Проект очищен, но автосохранение не записано.",
            )
        )
    try:
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Очистка проекта",
            ),
            QCoreApplication.translate(
                "ProjectLifecycleService",
                "Не удалось обновить автосохранение после очистки проекта. "
                "На диске может остаться предыдущее состояние. Сохраните проект "
                "перед закрытием. Подробности записаны в лог.",
            ),
        )
    except Exception:
        logger.exception("Failed to show new project autosave error dialog.")


def _mark_project_dirty_after_autosave_failure(handler) -> None:
    marker = getattr(handler.main_window_ref, "mark_dirty", None)
    if callable(marker):
        marker()
        return
    try:
        handler.main_window_ref.unsaved_changes = True
    except Exception:
        logger.exception("Failed to mark new project dirty after autosave failure.")


def _write_new_project_autosave(handler) -> bool:
    canvas = getattr(handler.main_window_ref, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None) if canvas is not None else None
    saver = getattr(data_manager, "save_auto_save_now", None)
    if not callable(saver):
        _show_new_project_autosave_error(
            handler,
            "DataManager.save_auto_save_now is unavailable.",
        )
        return False
    try:
        ok, path = saver()
    except Exception as exc:
        logger.exception("Failed to write new selector project autosave.")
        _show_new_project_autosave_error(
            handler,
            "save_auto_save_now raised an exception.",
            detail=str(exc),
        )
        return False
    if not ok:
        _show_new_project_autosave_error(
            handler,
            "save_auto_save_now returned false.",
            path=str(path or ""),
        )
        return False
    logger.info("New selector project autosave written: %s", path)
    return True


def _resolve_capture_timeline_clearer(capture_widget):
    clear_project_timeline = getattr(capture_widget, "clear_project_timeline", None)
    if callable(clear_project_timeline):
        return clear_project_timeline
    clear_frames = getattr(capture_widget, "clear_frames", None)
    if callable(clear_frames):
        return clear_frames
    return None


def _clear_capture_project_timeline_for_new_project(handler) -> bool:
    capture_widget = getattr(handler.main_window_ref, "screen_capture_widget", None)
    if capture_widget is None:
        return True
    clearer = _resolve_capture_timeline_clearer(capture_widget)
    if not callable(clearer):
        _show_new_project_reset_error(
            handler,
            "ScreenCaptureWidget.clear_project_timeline is unavailable.",
        )
        return False
    try:
        clearer()
    except Exception as exc:
        logger.exception("Failed to clear capture timeline for a new project.")
        _show_new_project_reset_error(
            handler,
            "Capture timeline reset raised an exception.",
            detail=str(exc),
        )
        return False
    logger.info("Capture project timeline cleared for new selector project.")
    return True


def _suspend_project_bound_async_work(handler, *, reason: str) -> None:
    """Pause old-project callbacks before clearing its data."""

    main_window = handler.main_window_ref
    from screen_selector.selector.application import code_tool_service

    code_tool_service.suspend_code_tool_handoff_for_project_transition(handler)
    ui_manager = getattr(main_window, "ui_manager", None)
    reset_voice_state = getattr(
        ui_manager,
        "reset_voice_annotation_state",
        None,
    )
    if callable(reset_voice_state):
        reset_voice_state(reason=reason)


def _commit_project_bound_async_reset(handler) -> None:
    from screen_selector.selector.application import code_tool_service

    code_tool_service.reset_code_tool_handoff_for_project_transition(handler)


def initiate_new_project(handler, *, check_current=None) -> NewProjectResult:
    """Use the normal save/discard decision, with optional late owner guards.

    The reservation spans modal loops and all reset callbacks. A second New
    Project cannot enter the same owner while its first decision is outstanding.
    """
    window = handler.main_window_ref
    if new_project_in_progress(window):
        return NewProjectResult("blocked", error_code="document.new_project_busy")
    window._new_project_transition_active = True
    try:
        return _initiate_new_project(handler, check_current=check_current)
    except NewProjectAdmissionError as exc:
        return NewProjectResult("blocked", error_code=str(exc))
    finally:
        window._new_project_transition_active = False


def _initiate_new_project(handler, *, check_current) -> NewProjectResult:
    def check():
        if check_current is not None:
            check_current()
    check()
    has_unsaved_changes = bool(
        getattr(handler.main_window_ref, "unsaved_changes", False)
    )
    has_content = project_has_content(handler.main_window_ref)
    decision = NEW_PROJECT_DECISION_DISCARD
    if has_unsaved_changes or has_content:
        decision = _prompt_new_project_decision(handler)
        if decision == NEW_PROJECT_DECISION_CANCEL:
            logger.info(
                "New project request cancelled by user: content=%s dirty=%s",
                has_content,
                has_unsaved_changes,
            )
            return NewProjectResult("cancelled")
        check()
        if (
            decision == NEW_PROJECT_DECISION_SAVE
            and not _save_before_new_project(handler)
        ):
            return NewProjectResult("blocked", error_code="document.save_not_completed")
        check()
        logger.info(
            "New project request accepted: decision=%s content=%s dirty=%s",
            decision,
            has_content,
            has_unsaved_changes,
        )

    check()
    _suspend_project_bound_async_work(handler, reason="new_project_transition_accepted")
    check()
    try:
        applied = _apply_project_reset(
            handler,
            preserve_timeline=False,
            success_message=QCoreApplication.translate(
                "ProjectLifecycleService", "Новый проект создан. Автосохранение обновлено."
            ),
        )
    except Exception:
        logger.exception("New project reset outcome is unknown.")
        return NewProjectResult("failed", committed=None,
                                error_code="document.reset_outcome_unknown", reset_started=True)
    return NewProjectResult("applied" if applied else "failed",
                            committed=True if applied else None,
                            error_code="" if applied else "document.reset_incomplete", reset_started=True)


def _reset_project_runtime_for_new_project(
    handler,
    *,
    preserve_timeline: bool = False,
) -> bool:
    main_window = handler.main_window_ref
    canvas = getattr(main_window, "canvas_controller", None)
    if canvas is None:
        _show_new_project_reset_error(
            handler,
            "CanvasController is unavailable.",
        )
        return False

    data_manager = (
        getattr(canvas, "data_manager", None) if canvas is not None else None
    )
    reset_data_manager = (
        getattr(data_manager, "reset_for_new_project", None)
        if data_manager is not None
        else None
    )
    clear_canvas = getattr(canvas, "clear_all_data", None)
    frame_capture_controller = getattr(
        main_window,
        "frame_bound_series_capture_controller",
        None,
    )
    reset_frame_capture = getattr(
        frame_capture_controller,
        "reset_project_state",
        None,
    )
    if data_manager is not None and not callable(reset_data_manager):
        _show_new_project_reset_error(
            handler,
            "DataManager.reset_for_new_project is unavailable.",
        )
        return False
    if not callable(clear_canvas):
        _show_new_project_reset_error(
            handler,
            "CanvasController.clear_all_data is unavailable.",
        )
        return False
    if not callable(reset_frame_capture):
        _show_new_project_reset_error(
            handler,
            "FrameBoundSeriesCaptureController.reset_project_state is unavailable.",
        )
        return False
    if (
        not preserve_timeline
        and getattr(main_window, "screen_capture_widget", None) is not None
        and not callable(
            _resolve_capture_timeline_clearer(main_window.screen_capture_widget)
        )
    ):
        _show_new_project_reset_error(
            handler,
            "ScreenCaptureWidget.clear_project_timeline is unavailable.",
        )
        return False

    try:
        if not reset_frame_capture():
            raise RuntimeError("frame_bound_project_reset_failed")
        if not preserve_timeline and not _clear_capture_project_timeline_for_new_project(
            handler
        ):
            return False
        if callable(reset_data_manager):
            reset_data_manager()
        clear_canvas()
        calibration = getattr(canvas, "camera_calibration_project_service", None)
        if calibration is not None:
            calibration.restore(None)
    except Exception as exc:
        logger.exception("Failed to reset selector runtime for a new project.")
        _show_new_project_reset_error(
            handler,
            "Runtime reset raised an exception.",
            detail=str(exc),
        )
        return False
    return True


def _sync_new_project_capture_context(handler) -> None:
    canvas = getattr(handler.main_window_ref, "canvas_controller", None)
    data_manager = (
        getattr(canvas, "data_manager", None) if canvas is not None else None
    )
    if data_manager is None:
        return
    builder = getattr(data_manager, "build_capture_context", None)
    setter = getattr(data_manager, "set_current_capture_context", None)
    if not callable(builder) or not callable(setter):
        logger.error(
            "Cannot sync new project capture context: DataManager API is "
            "incomplete."
        )
        return
    try:
        setter(builder())
    except Exception:
        logger.exception("Failed to sync capture context for a new project.")


def _refresh_info_panel_after_new_project(handler) -> None:
    info_panel = getattr(
        handler.main_window_ref,
        "info_panel_controller",
        None,
    )
    if info_panel is None:
        return
    info_panel.clear_all_displays()
    info_panel.refresh_element_tree()


def _apply_project_reset(
    handler,
    *,
    preserve_timeline: bool,
    success_message: str,
    pixmap=None,
    image_source=None,
) -> bool:
    """One reset boundary shared by New Project and explicit cleanup."""
    frame_service = getattr(handler.main_window_ref, "frame_service", None)
    if frame_service is not None:
        frame_service.cancel_pending_capture()
    _commit_project_bound_async_reset(handler)
    if not _reset_project_runtime_for_new_project(
        handler,
        preserve_timeline=preserve_timeline,
    ):
        return False
    window = handler.main_window_ref
    canvas = window.canvas_controller
    if image_source is not None:
        canvas.set_image_source(image_source)
        canvas.data_manager.set_current_capture_context(
            image_source.context.to_capture_context()
        )
    elif pixmap is not None:
        canvas.set_base_image(pixmap)
    _sync_new_project_capture_context(handler)
    _refresh_info_panel_after_new_project(handler)

    canvas.current_project_file_path = None
    canvas.current_project_name = None
    reset_history = getattr(window, "_reset_undo_history_for_current_project", None)
    if callable(reset_history):
        reset_history(initially_clean=True)
    if hasattr(canvas, "data_manager"):
        canvas.data_manager.set_current_save_profile_payload({})
    if hasattr(handler, "reset_save_profile"):
        handler.reset_save_profile()
    window.refresh_project_identity()

    if not _write_new_project_autosave(handler):
        _mark_project_dirty_after_autosave_failure(handler)
        return False
    window.update_status_bar(success_message)
    window.mark_clean()
    return True


def clear_current_project(handler, *, preserve_source: bool) -> bool:
    """Clear the working project; named files and Learning stores stay owned."""
    canvas = handler.main_window_ref.canvas_controller
    source = getattr(canvas, "image_source", None) if preserve_source else None
    # The source object retains pixels, source identity and coordinate context.
    # Geometry-only Canvas has no image source to preserve.
    pixmap = (
        getattr(canvas, "base_pixmap", None)
        if preserve_source and source is None
        else None
    )
    if pixmap is not None:
        pixmap = pixmap.copy()
    _suspend_project_bound_async_work(handler, reason="clear_project_confirmed")
    message = (
        QCoreApplication.translate(
            "ProjectLifecycleService",
            "Разметка очищена. Изображение и таймлайн сохранены. Автосохранение обновлено.",
        )
        if preserve_source
        else QCoreApplication.translate(
            "ProjectLifecycleService",
            "Проект, изображение и таймлайн очищены. Автосохранение обновлено.",
        )
    )
    return _apply_project_reset(
        handler,
        preserve_timeline=preserve_source,
        success_message=message,
        image_source=source,
        pixmap=pixmap,
    )
