from __future__ import annotations

import logging
import os
from typing import Optional

from PySide6.QtCore import QCoreApplication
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
            QCoreApplication.translate("CanvasProjectIo", "Сохранить проект как..."),
            os.path.join(initial_dir, initial_filename),
            QCoreApplication.translate(
                "CanvasProjectIo", "Файлы JSON (*.json);;Все файлы (*)"
            ),
        )
        if not path:
            logger.info("CanvasController: Saving canceled by the user.")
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
            "Project '%s' saved successfully to %s",
            effective_project_name,
            actual_filepath,
        )
    else:
        logger.error("Failed to save the project to %s", actual_filepath)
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
            QCoreApplication.translate("CanvasProjectIo", "Загрузить проект"),
            initial_dir,
            QCoreApplication.translate(
                "CanvasProjectIo", "Файлы JSON (*.json);;Все файлы (*)"
            ),
        )
        if not path:
            logger.info("CanvasController: Loading canceled by the user.")
            return False
        actual_filepath = path

    logger.info("CanvasController: Loading project from %s", actual_filepath)
    result = controller.data_manager.load_annotations(actual_filepath)
    if result.committed:
        logger.info(
            "Project '%s' loaded successfully from %s",
            controller.current_project_name,
            actual_filepath,
        )
    else:
        logger.error("Failed to load the project from %s", actual_filepath)
    return result.committed
