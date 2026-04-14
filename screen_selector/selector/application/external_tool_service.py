from __future__ import annotations

import logging
import os
import subprocess
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

logger = logging.getLogger(__name__)


def open_automation_manager(handler) -> None:
    """Открывает окно Automation Manager и передает путь к последнему скрипту."""
    script_arg = handler.last_exported_script_path
    try:
        if not hasattr(handler.main_window_ref, "_automation_manager_window"):
            from automation_runtime.manager_gui.automation_manager.config import (
                apply_theme,
            )
            from automation_runtime.manager_gui.automation_manager.window import (
                AutomationManagerWindow,
            )

            app = QApplication.instance()
            if app:
                apply_theme(app)
            handler.main_window_ref._automation_manager_window = (
                AutomationManagerWindow(initial_script_path=script_arg)
            )
        else:
            window = handler.main_window_ref._automation_manager_window
            if script_arg:
                window.script_path_edit.setText(str(script_arg))

        window = handler.main_window_ref._automation_manager_window
        window.show()
        window.raise_()
        window.activateWindow()
    except Exception as e:
        logger.error("Ошибка запуска Automation Manager: %s", e, exc_info=True)
        QMessageBox.critical(
            handler.main_window_ref,
            handler.main_window_ref.tr("Automation Runtime"),
            handler.main_window_ref.tr(
                f"Не удалось запустить Automation Manager:\n{e}"
            ),
        )


def open_current_project_folder(handler) -> None:
    """Открывает папку текущего проекта системным файловым менеджером."""
    path = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if not path or not os.path.exists(path):
        QMessageBox.information(
            handler.main_window_ref,
            handler.main_window_ref.tr("Текущий проект"),
            handler.main_window_ref.tr("Текущий проект не выбран."),
        )
        return

    folder = os.path.dirname(path)
    try:
        if sys.platform.startswith("win"):
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])
    except Exception as e:
        logger.error("Ошибка открытия папки проекта: %s", e, exc_info=True)
        QMessageBox.warning(
            handler.main_window_ref,
            handler.main_window_ref.tr("Текущий проект"),
            handler.main_window_ref.tr(f"Не удалось открыть папку проекта:\n{e}"),
        )
