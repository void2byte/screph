"""
Модуль стратегий сохранения проекта.

Предоставляет абстракцию для различных типов сохранения проекта
с унифицированным интерфейсом и устранением дублирования кода.
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, List, TYPE_CHECKING

if TYPE_CHECKING:
    from screen_selector.selector.application.save_service import (
        ProjectSaveService,
    )

logger = logging.getLogger(__name__)


@dataclass
class SaveContext:
    """Контекст сохранения проекта."""

    project_dir: str
    project_name: str
    json_path: str
    elements: List
    code_tool_enabled: bool = False
    code_tool_name: str = ""
    data_manager: Optional[object] = None


class SaveStrategy(ABC):
    """Базовый класс стратегии сохранения."""

    @abstractmethod
    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """
        Подготавливает проект после сохранения JSON (копирование файлов, генерация кода и т.д.).

        Args:
            context: Контекст сохранения с информацией о проекте.
            action_handler: Ссылка на ProjectSaveService для доступа к методам генерации.

        Returns:
            True если подготовка успешна, False в случае ошибки.
        """
        pass

    @abstractmethod
    def get_success_message(self, context: SaveContext) -> str:
        """Возвращает сообщение об успешном сохранении."""
        pass

    @abstractmethod
    def get_dialog_message(self, context: SaveContext) -> str:
        """Возвращает сообщение для диалога об успехе."""
        pass


class BasicSaveStrategy(SaveStrategy):
    """Стратегия базового сохранения (только JSON)."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """Для базового сохранения дополнительные действия не требуются."""
        return True

    def get_success_message(self, context: SaveContext) -> str:
        return f"Проект сохранен: {context.json_path}"

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = f"Проект сохранен в:\n{context.project_dir}"
        if context.code_tool_enabled and context.code_tool_name:
            msg += f"\n\n✅ {context.code_tool_name} запущен."
        return msg


class PyAutoGuiSaveStrategy(SaveStrategy):
    """Стратегия сохранения с использованием PyAutoGUI."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """Копирует гайд PyAutoGUI и генерирует main.py."""
        try:
            # Копируем гайд PyAutoGUI
            from screen_selector.selector.application.save_service import (
                PYAUTOGUI_GUIDE_PATH,
            )

            action_handler._copy_guide(context.project_dir, PYAUTOGUI_GUIDE_PATH)

            # Генерируем main.py для PyAutoGUI
            action_handler._generate_pyautogui_main_py(
                context.project_dir, context.project_name
            )

            return True
        except Exception as e:
            logger.error(f"Ошибка при подготовке PyAutoGUI проекта: {e}", exc_info=True)
            return False

    def get_success_message(self, context: SaveContext) -> str:
        msg = f"Проект сохранен с PyAutoGUI: {context.project_dir}"
        if context.code_tool_enabled and context.code_tool_name:
            msg += f"\n{context.code_tool_name} запущен."
        return msg

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = f"Проект сохранен в:\n{context.project_dir}\n\nИспользуется PyAutoGUI для эмуляции.\nНе забудьте установить: pip install pyautogui"
        if context.code_tool_enabled and context.code_tool_name:
            msg += f"\n\n✅ {context.code_tool_name} запущен."
        return msg


class ClickermannSaveStrategy(SaveStrategy):
    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        try:
            from screen_selector.selector.application.save_service import (
                CLICKERMANN_GUIDE_PATH,
            )

            action_handler._copy_guide(context.project_dir, CLICKERMANN_GUIDE_PATH)
            action_handler._generate_clickermann_script(
                context.project_dir, context.project_name
            )
            return True
        except Exception as e:
            logger.error(
                f"Ошибка при подготовке Clickermann проекта: {e}", exc_info=True
            )
            return False

    def get_success_message(self, context: SaveContext) -> str:
        msg = f"Проект сохранен с Clickermann: {context.project_dir}"
        if context.code_tool_enabled and context.code_tool_name:
            msg += f"\n{context.code_tool_name} запущен."
        return msg

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = (
            f"Проект сохранен в:\n{context.project_dir}\n\n"
            "Добавлен сценарий Clickermann (main.cms)."
        )
        if context.code_tool_enabled and context.code_tool_name:
            msg += f"\n\n✅ {context.code_tool_name} запущен."
        return msg

