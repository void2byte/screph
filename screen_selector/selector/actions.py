import json
import logging
from pathlib import Path
from typing import Optional, TYPE_CHECKING

import os
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.persistence.save_strategies import (
    SaveStrategy,
    PyAutoGuiSaveStrategy,
    ClickermannSaveStrategy,
)
from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application import element_action_service
from screen_selector.selector.application import external_tool_service
from screen_selector.selector.application import project_file_service
from screen_selector.selector.application import project_lifecycle_service
from screen_selector.selector.application import project_save_flow_service
from screen_selector.selector.application import project_script_service
from ide_interaction.code_interaction import CodeInteractionManager
from settings_modules.settings_manager import SettingsManager
from utils.app_paths import get_runtime_file

if TYPE_CHECKING:
    from .main_window import MainWindow

logger = logging.getLogger(__name__)

PROJECT_PATH = os.fspath(get_runtime_file("automation_runtime", "project"))

class MainWindowActionHandler:
    def __init__(
        self, main_window_ref: "MainWindow", default_save_dir: Optional[str] = None
    ):
        self.main_window_ref = main_window_ref
        self.default_save_dir = default_save_dir
        self.code_tool_autostart_enabled = False
        self.last_exported_script_path: Optional[str] = None
        self._code_interaction_manager = CodeInteractionManager()
        try:
            settings_manager = getattr(self.main_window_ref, "settings_manager", None)
            if settings_manager is None:
                settings_manager = SettingsManager.instance()
            self.code_tool_autostart_enabled = bool(
                settings_manager.get_setting(
                    "code.tool.autostart", False, expected_type=bool
                )
            )
        except Exception:
            self.code_tool_autostart_enabled = False

    def _show_detailed_dialog(
        self,
        title: str,
        text: str,
        details: str = "",
        icon: QMessageBox.Icon = QMessageBox.Icon.Warning,
    ) -> None:
        box = QMessageBox(self.main_window_ref)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setText(text)
        if details:
            box.setDetailedText(details)
        box.exec()

    def _validate_elements(self) -> bool:
        """Проверяет наличие элементов для сохранения.

        Returns:
            True если есть элементы, False если нечего сохранять.
        """
        if not self.main_window_ref.selection_manager.get_all_elements_flat():
            QMessageBox.information(
                self.main_window_ref,
                self.main_window_ref.tr("Нечего сохранять"),
                self.main_window_ref.tr("Нет элементов для сохранения."),
            )
            return False
        return True

    def _get_project_name_from_user(
        self, default_name: str = "my_project"
    ) -> Optional[str]:
        return project_save_flow_service.get_project_name_from_user(self, default_name)

    def _get_current_project_base_dir(self) -> Optional[str]:
        return project_save_flow_service.get_current_project_base_dir(self)

    def _get_project_save_options(
        self, default_name: str = "my_project"
    ) -> Optional[tuple[str, bool]]:
        return project_save_flow_service.get_project_save_options(self, default_name)

    def _save_with_strategy(
        self, strategy: SaveStrategy, default_project_name: str = "my_project"
    ) -> bool:
        return project_save_flow_service.save_with_strategy(
            self,
            strategy,
            default_project_name=default_project_name,
            default_project_dir=PROJECT_PATH,
        )

    def set_code_tool_autostart_enabled(self, enabled: bool):
        """Включает/выключает автозапуск инструмента кода при сохранении проекта."""
        self.code_tool_autostart_enabled = enabled
        logger.info(
            f"Автозапуск инструмента кода {'включен' if enabled else 'выключен'}"
        )
        try:
            SettingsManager.instance().set_setting(
                "code.tool.autostart", bool(enabled)
            )
        except Exception:
            pass

    def set_code_tool_mode(self, mode: str):
        """Обновляет выбранный редактор кода для панели проекта и вкладки IDE."""
        normalized_mode = str(mode or "").strip().lower() or "pearai"
        try:
            SettingsManager.instance().set_setting("code.mode", normalized_mode)
        except Exception:
            logger.exception(
                "Не удалось сохранить выбранный редактор кода: %s", normalized_mode
            )
            return

        try:
            self._code_interaction_manager.set_mode(normalized_mode)
        except Exception:
            logger.exception(
                "Не удалось переключить backend редактора кода: %s",
                normalized_mode,
            )
        logger.info("Выбран редактор кода для панели проекта: %s", normalized_mode)

    def open_code_tool(self):
        path = getattr(
            self.main_window_ref.canvas_controller, "current_project_file_path", ""
        )
        output_dir = None
        if path and os.path.exists(path):
            try:
                p = Path(path)
                output_dir = p.parent
            except Exception:
                output_dir = None

        if output_dir is None:
            output_dir = Path(PROJECT_PATH)
        code_tool_service.launch_code_tool(self, str(output_dir))

    def save_elements(self):
        """Сохраняет текущие элементы проекта в JSON-файл."""
        project_file_service.save_elements(self, PROJECT_PATH)

    def quick_save(self):
        """Быстрое сохранение в текущий файл проекта без диалога."""
        project_file_service.quick_save(self, PROJECT_PATH)

    # save_as удалён — эквивалентен save_elements, используйте save_elements напрямую

    def _copy_guide(self, project_dir: str, guide_path: str) -> None:
        """Копирует guide-файл в папку проекта для save strategies."""
        try:
            project_script_service.copy_guide(project_dir, guide_path)
        except Exception as e:
            logger.error(f"Ошибка при копировании гайда: {e}", exc_info=True)

    def save_pyautogui_project(self):
        """Сохраняет проект с использованием PyAutoGUI для эмуляции."""
        strategy = PyAutoGuiSaveStrategy()
        self._save_with_strategy(strategy, default_project_name="my_pyautogui_project")

    def save_clickermann_project(self):
        strategy = ClickermannSaveStrategy()
        self._save_with_strategy(strategy, default_project_name="my_clickermann_project")

    def _generate_pyautogui_main_py(self, project_dir: str, project_name: str):
        """Генерирует main.py для проекта с использованием PyAutoGUI."""
        exported_path = project_script_service.generate_pyautogui_main_py(
            self,
            project_dir,
            project_name,
        )
        if exported_path:
            self.last_exported_script_path = exported_path

    def _generate_clickermann_script(self, project_dir: str, project_name: str):
        exported_path = project_script_service.generate_clickermann_script(
            self,
            project_dir,
            project_name,
        )
        if exported_path:
            self.last_exported_script_path = exported_path

    def load_elements(self):
        """Открывает проект из JSON-файла и загружает его данные в редактор."""
        project_file_service.load_elements(self, PROJECT_PATH)

    # --- Screenshot and Project Handling ---

    def initiate_new_project(self):
        """Инициирует создание нового проекта, запрашивая скриншот."""
        project_lifecycle_service.initiate_new_project(self)

    def _handle_new_project_screenshot(self, pixmap: QPixmap):
        """Обрабатывает готовый скриншот для нового проекта."""
        project_lifecycle_service.handle_new_project_screenshot(self, pixmap)

    def _handle_annotation_screenshot(self, pixmap: QPixmap, filepath: str):
        """Обрабатывает готовый скриншот для обновления фона."""
        project_lifecycle_service.handle_annotation_screenshot(
            self,
            pixmap,
            filepath,
        )

    # --- Element Operations ---

    def handle_delete_selected_element(self):
        """Обрабатывает запрос на удаление выбранного элемента."""
        element_action_service.delete_selected_element(self)

    # --- Magnifier Action --- (Новый раздел)
    def toggle_magnifier_action(self):
        """Обрабатывает действие переключения лупы."""
        element_action_service.toggle_magnifier(self)

    def open_automation_manager(self):
        external_tool_service.open_automation_manager(self)

    def open_current_project_folder(self):
        external_tool_service.open_current_project_folder(self)

    # --- Helper Methods (Если нужны) ---
    # def _some_helper_method(self):
    #     pass


# Дальнейший код файла, если есть...



