from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QFileDialog, QMessageBox

from . import code_tool_service
from . import project_save_flow_service

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)


def save_elements(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> None:
    """Сохраняет текущий проект в JSON-файл с выбором пути."""
    if not handler._validate_elements():
        return

    initial_dir = (
        project_save_flow_service.get_current_project_base_dir(handler)
        or default_project_dir
    )
    file_path, _ = QFileDialog.getSaveFileName(
        handler.main_window_ref,
        "Сохранить элементы",
        initial_dir,
        "JSON Files (*.json);;All Files (*)",
    )
    if not file_path:
        return

    _save_annotations_to_path(
        handler,
        file_path=file_path,
        success_status=f"Элементы сохранены в файл: {file_path}",
        success_log=f"Элементы сохранены в файл: {file_path}",
        error_text=handler.main_window_ref.tr(
            f"Не удалось сохранить элементы в файл: {file_path}. Подробности в логах."
        ),
    )


def quick_save(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> None:
    """Быстрое сохранение в текущий файл проекта без диалога."""
    if not handler._validate_elements():
        return

    current_path = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if not current_path:
        logger.info(
            "Быстрое сохранение: файл проекта не установлен, открываю диалог сохранения."
        )
        save_elements(handler, default_project_dir)
        return

    _save_annotations_to_path(
        handler,
        file_path=current_path,
        success_status=f"Проект сохранен: {current_path}",
        success_log=f"Быстрое сохранение: {current_path}",
        error_text=handler.main_window_ref.tr(f"Не удалось сохранить: {current_path}"),
    )


def load_elements(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> None:
    """Открывает проект через канонический load flow CanvasController."""
    initial_dir = (
        project_save_flow_service.get_current_project_base_dir(handler)
        or default_project_dir
    )
    file_path, _ = QFileDialog.getOpenFileName(
        handler.main_window_ref,
        "Открыть проект",
        initial_dir,
        "JSON Files (*.json);;All Files (*)",
    )
    if not file_path:
        return

    try:
        success = handler.main_window_ref.canvas_controller.load_project(file_path)
        if not success:
            QMessageBox.critical(
                handler.main_window_ref,
                handler.main_window_ref.tr("Ошибка"),
                handler.main_window_ref.tr(
                    f"Не удалось открыть проект: {file_path}. Подробности в логах."
                ),
            )
            return

        project_name = (
            getattr(
                handler.main_window_ref.canvas_controller, "current_project_name", ""
            )
            or os.path.splitext(os.path.basename(file_path))[0]
        )
        handler.main_window_ref.update_status_bar(f"Проект открыт: {file_path}")
        logger.info("Проект открыт: %s", file_path)
        handler.main_window_ref.mark_clean()
        if hasattr(handler.main_window_ref, "update_current_project_label"):
            handler.main_window_ref.update_current_project_label(project_name)
    except Exception as e:
        logger.error("Ошибка при открытии проекта: %s", e, exc_info=True)
        QMessageBox.critical(
            handler.main_window_ref,
            handler.main_window_ref.tr("Ошибка"),
            handler.main_window_ref.tr(f"Не удалось открыть проект: {e}"),
        )


def _save_annotations_to_path(
    handler: "MainWindowActionHandler",
    *,
    file_path: str,
    success_status: str,
    success_log: str,
    error_text: str,
) -> bool:
    data_manager = getattr(handler.main_window_ref.canvas_controller, "data_manager", None)
    if not data_manager:
        logger.error("DataManager не найден в CanvasController.")
        QMessageBox.critical(
            handler.main_window_ref,
            handler.main_window_ref.tr("Ошибка"),
            handler.main_window_ref.tr("Внутренняя ошибка: DataManager не найден."),
        )
        return False

    try:
        project_name = os.path.splitext(os.path.basename(file_path))[0]
        success = data_manager.save_annotations(
            filepath=file_path,
            project_name=project_name,
        )
        if not success:
            QMessageBox.critical(
                handler.main_window_ref,
                handler.main_window_ref.tr("Ошибка"),
                error_text,
            )
            return False

        handler.main_window_ref.update_status_bar(success_status)
        logger.info(success_log)
        handler.main_window_ref.mark_clean()

        controller = handler.main_window_ref.canvas_controller
        controller.current_project_file_path = file_path
        controller.current_project_name = project_name
        if hasattr(handler.main_window_ref, "update_current_project_label"):
            handler.main_window_ref.update_current_project_label(project_name)

        _send_code_tool_context_after_save(handler, file_path)
        return True
    except Exception as e:
        logger.error("Ошибка при сохранении элементов: %s", e, exc_info=True)
        QMessageBox.critical(
            handler.main_window_ref,
            handler.main_window_ref.tr("Ошибка"),
            handler.main_window_ref.tr(f"Не удалось сохранить элементы: {e}"),
        )
        return False


def _send_code_tool_context_after_save(
    handler: "MainWindowActionHandler", file_path: str
) -> None:
    project_dir = os.path.dirname(file_path)
    if handler.code_tool_autostart_enabled:
        logger.info("Автозапуск инструмента кода включен для проекта: %s", file_path)
        code_tool_service.launch_code_tool(handler, project_dir)
    else:
        logger.info("Автозапуск инструмента кода выключен для проекта: %s", file_path)

    code_tool_service.send_code_context(handler, project_dir, file_path)
