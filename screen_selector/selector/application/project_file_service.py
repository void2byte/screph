from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog

from . import project_save_flow_service

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler


def save_elements(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> bool:
    """Saves the current project using the active save profile."""
    return project_save_flow_service.save_with_current_profile(
        handler,
        default_project_dir=default_project_dir,
    )


def quick_save(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> bool:
    """Quick save uses the common save flow."""
    return project_save_flow_service.save_with_current_profile(
        handler,
        default_project_dir=default_project_dir,
    )


def load_elements(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> None:
    """Opens a project through the canonical load flow of CanvasController."""
    initial_dir = (
        project_save_flow_service.get_current_project_base_dir(handler)
        or default_project_dir
    )
    file_path, _ = QFileDialog.getOpenFileName(
        handler.main_window_ref,
        QCoreApplication.translate('ProjectFileService', "Открыть проект"),
        initial_dir,
        QCoreApplication.translate('ProjectFileService', "JSON Files (*.json);;All Files (*)"),
    )
    if not file_path:
        return

    from screen_selector.selector.project_io.service import request_project_open

    request_project_open(handler, file_path)
