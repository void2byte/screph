from __future__ import annotations

import logging
import os
from typing import Optional

from PySide6.QtWidgets import QFileDialog

logger = logging.getLogger(__name__)


def save_project(
    controller,
    default_projects_dir: str,
    filepath: Optional[str] = None,
    project_name: Optional[str] = None,
) -> bool:
    actual_filepath = filepath if filepath else controller.current_project_file_path

    if not actual_filepath:
        initial_dir = (
            os.path.dirname(controller.current_project_file_path)
            if controller.current_project_file_path
            else default_projects_dir
        )
        initial_filename = (
            os.path.basename(controller.current_project_file_path)
            if controller.current_project_file_path
            else "project.json"
        )

        path, _ = QFileDialog.getSaveFileName(
            controller.view,
            "Сохранить проект как...",
            os.path.join(initial_dir, initial_filename),
            "JSON Files (*.json);;All Files (*)",
        )
        if not path:
            logger.info("CanvasController: Сохранение отменено пользователем.")
            return False
        actual_filepath = path

    effective_project_name = project_name
    if not effective_project_name and actual_filepath:
        effective_project_name = os.path.splitext(os.path.basename(actual_filepath))[0]
    elif not effective_project_name:
        effective_project_name = "Untitled Project"

    logger.info(
        "CanvasController: Saving project to %s with name '%s'",
        actual_filepath,
        effective_project_name,
    )
    success = controller.data_manager.save_annotations(
        actual_filepath, project_name=effective_project_name
    )

    if success:
        controller.current_project_file_path = actual_filepath
        controller.current_project_name = effective_project_name
        logger.info(
            "Проект '%s' успешно сохранен в %s",
            effective_project_name,
            actual_filepath,
        )
    else:
        logger.error("Не удалось сохранить проект в %s", actual_filepath)
    return success


def load_project(
    controller,
    default_projects_dir: str,
    filepath: Optional[str] = None,
) -> bool:
    actual_filepath = filepath
    if not actual_filepath:
        initial_dir = (
            os.path.dirname(controller.current_project_file_path)
            if controller.current_project_file_path
            else default_projects_dir
        )
        path, _ = QFileDialog.getOpenFileName(
            controller.view,
            "Загрузить проект",
            initial_dir,
            "JSON Files (*.json);;All Files (*)",
        )
        if not path:
            logger.info("CanvasController: Загрузка отменена пользователем.")
            return False
        actual_filepath = path

    logger.info("CanvasController: Loading project from %s", actual_filepath)
    elements_loaded, edges_loaded = controller.data_manager.load_annotations(
        actual_filepath
    )
    success = bool(elements_loaded or edges_loaded)

    if success:
        controller.current_project_file_path = actual_filepath
        controller.current_project_name = os.path.splitext(
            os.path.basename(actual_filepath)
        )[0]
        logger.info(
            "Проект '%s' успешно загружен из %s",
            controller.current_project_name,
            actual_filepath,
        )
        controller.project_data_loaded.emit()
    else:
        logger.error("Не удалось загрузить проект из %s", actual_filepath)
    return success
