from __future__ import annotations

from ui_common import notifications

import logging
import os
import subprocess
import sys

from PySide6.QtCore import QCoreApplication

from . import external_tool_service
from .save_profile_service import resolve_open_result_kind

logger = logging.getLogger(__name__)


def open_result_blocker(handler) -> str:
    """Why there is no result to open yet, or an empty string; the disk is not touched."""
    try:
        open_kind = resolve_open_result_kind(
            handler.get_save_profile(), program_mode=handler._current_program_mode())
    except (RuntimeError, ValueError):
        return ""  # The command itself explains an unavailable environment.
    if open_kind in {"automation_manager", "cv_workspace"}:
        return ""  # Windows of the program: they open without a project file.
    state = handler.main_window_ref.project_state.state
    if state.path and not state.file_missing:
        return ""
    return QCoreApplication.translate(
        'ResultOpenService', "Сначала сохраните проект, чтобы появился результат для открытия.")


def open_result(handler) -> None:
    getter = getattr(handler, "get_save_profile", None)
    profile = getter() if callable(getter) else None
    program_mode_getter = getattr(handler, "_current_program_mode", None)
    if not callable(program_mode_getter):
        logger.error("Result-open handler has no ProgramMode provider")
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ResultOpenService', "Открыть результат"),
            QCoreApplication.translate('ResultOpenService', "Не удалось определить активный режим проекта."),
        )
        return
    try:
        program_mode = program_mode_getter()
        open_kind = resolve_open_result_kind(profile, program_mode=program_mode)
    except (RuntimeError, ValueError) as exc:
        logger.error("Project consumer unavailable: %s", exc)
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ResultOpenService', "Открыть результат"),
            QCoreApplication.translate(
                'ResultOpenService',
                "Выбранная среда проекта недоступна. Выберите совместимую среду "
                "или верните прежний режим:\n{}",
            ).format(exc),
        )
        return

    if open_kind == "automation_manager":
        external_tool_service.open_run_inspection(handler)
        return

    if open_kind == "cv_workspace":
        _open_cv_workspace(handler)
        return

    current_path = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if not current_path or not os.path.exists(current_path):
        notifications.information(
            handler.main_window_ref,
            QCoreApplication.translate('ResultOpenService', "Открыть результат"),
            QCoreApplication.translate('ResultOpenService', "Сначала сохраните проект, чтобы появился результат для открытия."),
        )
        return

    project_dir = os.path.dirname(current_path)
    if open_kind == "ros_workspace":
        from screen_selector.selector.persistence.project_location import resolve_project_location
        from ros_integration.code_target import open_saved_ros_result_code
        try:
            location = resolve_project_location(current_path)
            open_saved_ros_result_code(location.canonical_path, location.workspace_root,
                settings_manager=handler.main_window_ref.settings_manager,
                parent=handler.main_window_ref)
        except Exception as exc:
            logger.error("Failed to open the ROS sources: %s", exc, exc_info=True)
            notifications.warning(handler.main_window_ref,
                QCoreApplication.translate('ResultOpenService', "Открыть результат"),
                QCoreApplication.translate('ResultOpenService', "Не удалось открыть исходники ROS:\n{error}").format(error=exc))
        return
    target_path = project_dir
    if open_kind == "main_py":
        candidate = os.path.join(project_dir, "main.py")
        target_path = candidate if os.path.exists(candidate) else project_dir

    _open_path_in_system(handler, target_path)


def _open_cv_workspace(handler) -> None:
    window = handler.main_window_ref
    try:
        ensure_capture_ui = getattr(window, "ensure_capture_ui", None)
        if not callable(ensure_capture_ui):
            raise RuntimeError("Selector window has no capture UI entry point")
        ensure_capture_ui(show=False)
        tabs = getattr(window, "capture_tabs", None)
        roi_page = getattr(window, "cv_panel_scroll", None)
        if tabs is None or roi_page is None:
            raise RuntimeError("CV workspace tab is unavailable")
        index = int(tabs.indexOf(roi_page))
        if index < 0:
            raise RuntimeError("CV workspace tab is not registered")
        tabs.setCurrentIndex(index)
        dock = getattr(window, "capture_dock", None)
        if dock is not None:
            dock.show()
            dock.raise_()
    except Exception as exc:
        logger.error("Failed to open the built-in CV environment: %s", exc, exc_info=True)
        notifications.warning(
            window,
            QCoreApplication.translate('ResultOpenService', "Открыть результат"),
            QCoreApplication.translate('ResultOpenService', "Не удалось открыть встроенную CV-среду Screph:\n{error}").format(
                error=exc
            ),
        )


def _open_path_in_system(handler, path_value: str) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(path_value)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path_value])
        else:
            subprocess.Popen(["xdg-open", path_value])
    except Exception as exc:
        logger.error("Error opening result %s: %s", path_value, exc, exc_info=True)
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ResultOpenService', "Открыть результат"),
            QCoreApplication.translate('ResultOpenService', "Не удалось открыть результат:\n{error}").format(error=exc),
        )
