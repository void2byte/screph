from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application.save_service import (
    CLICKERMANN_GUIDE_PATH,
    PYAUTOGUI_GUIDE_PATH,
)
from screen_selector.selector.persistence.save_strategies import (
    ClickermannSaveStrategy,
    PyAutoGuiSaveStrategy,
    SaveContext,
    SaveStrategy,
)

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)


def get_current_project_base_dir(handler: "MainWindowActionHandler") -> Optional[str]:
    path = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if path and os.path.exists(path):
        return os.path.dirname(path)
    return None


def get_project_name_from_user(
    handler: "MainWindowActionHandler", default_name: str = "my_project"
) -> Optional[str]:
    current_name = (
        getattr(handler.main_window_ref.canvas_controller, "current_project_name", "")
        or default_name
    )
    project_name, ok = QInputDialog.getText(
        handler.main_window_ref,
        handler.main_window_ref.tr("Название проекта"),
        handler.main_window_ref.tr("Введите название проекта:"),
        text=current_name,
    )
    if not ok or not project_name.strip():
        return None
    return project_name.strip().replace(" ", "_")


def get_project_save_options(
    handler: "MainWindowActionHandler",
    default_name: str = "my_project",
) -> Optional[tuple[str, bool]]:
    current_name = (
        getattr(handler.main_window_ref.canvas_controller, "current_project_name", "")
        or default_name
    )
    base_dir = get_current_project_base_dir(handler)
    if not base_dir:
        project_name = get_project_name_from_user(handler, default_name)
        if not project_name:
            return None
        return project_name, False

    dialog = QDialog(handler.main_window_ref)
    dialog.setWindowTitle(handler.main_window_ref.tr("Сохранение проекта"))
    layout = QVBoxLayout(dialog)

    name_label = QLabel(handler.main_window_ref.tr("Название проекта"))
    name_edit = QLineEdit()
    name_edit.setText(current_name)
    layout.addWidget(name_label)
    layout.addWidget(name_edit)

    parent_label = QLabel(
        handler.main_window_ref.tr("Текущий проект: ") + os.path.basename(base_dir)
    )
    layout.addWidget(parent_label)

    sub_checkbox = QCheckBox(
        handler.main_window_ref.tr("Сохранить как подпроект текущего проекта")
    )
    layout.addWidget(sub_checkbox)

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() != QDialog.Accepted:
        return None

    project_name = name_edit.text().strip()
    if not project_name:
        return None
    return project_name.replace(" ", "_"), sub_checkbox.isChecked()


def save_with_strategy(
    handler: "MainWindowActionHandler",
    strategy: SaveStrategy,
    *,
    default_project_name: str = "my_project",
    default_project_dir: str,
) -> bool:
    if not handler._validate_elements():
        return False

    result = get_project_save_options(handler, default_project_name)
    if not result:
        return False

    project_name, use_subproject = result
    base_dir = default_project_dir
    if use_subproject:
        current_base = get_current_project_base_dir(handler)
        if current_base:
            base_dir = current_base

    project_dir = os.path.join(base_dir, project_name)
    try:
        os.makedirs(project_dir, exist_ok=True)
        logger.info("Создана папка проекта: %s", project_dir)
    except Exception as e:
        logger.error("Не удалось создать папку проекта: %s", e)
        QMessageBox.critical(
            handler.main_window_ref,
            handler.main_window_ref.tr("Ошибка"),
            handler.main_window_ref.tr(f"Не удалось создать папку проекта: {e}"),
        )
        return False

    project_json_path = os.path.join(project_dir, f"{project_name}.json")
    try:
        data_manager = handler.main_window_ref.canvas_controller.data_manager
        if not data_manager:
            logger.error("DataManager не найден.")
            return False

        if not data_manager.save_annotations(
            filepath=project_json_path,
            project_name=project_name,
        ):
            QMessageBox.critical(
                handler.main_window_ref,
                handler.main_window_ref.tr("Ошибка"),
                handler.main_window_ref.tr("Не удалось сохранить данные проекта."),
            )
            return False
    except Exception as e:
        logger.error("Ошибка при сохранении проекта: %s", e, exc_info=True)
        return False

    context = SaveContext(
        project_dir=project_dir,
        project_name=project_name,
        json_path=project_json_path,
        elements=handler.main_window_ref.selection_manager.get_all_elements_flat(),
        code_tool_enabled=handler.code_tool_autostart_enabled,
        code_tool_name=code_tool_service.get_code_tool_name(handler),
        data_manager=data_manager,
    )

    if not strategy.prepare_project(context, handler):
        return False

    guide_path = _resolve_guide_path(strategy)
    if handler.code_tool_autostart_enabled:
        logger.info("Автозапуск инструмента кода включен для проекта: %s", project_dir)
        code_tool_service.launch_code_tool(handler, project_dir)
    else:
        logger.info("Автозапуск инструмента кода выключен для проекта: %s", project_dir)

    code_tool_service.send_code_context(
        handler,
        project_dir,
        project_json_path,
        guide_path,
    )

    controller = handler.main_window_ref.canvas_controller
    controller.current_project_file_path = project_json_path
    controller.current_project_name = project_name
    if hasattr(handler.main_window_ref, "update_current_project_label"):
        handler.main_window_ref.update_current_project_label(project_name)
    handler.main_window_ref.mark_clean()
    handler.main_window_ref.update_status_bar(strategy.get_success_message(context))
    QMessageBox.information(
        handler.main_window_ref,
        handler.main_window_ref.tr("Успех"),
        handler.main_window_ref.tr(strategy.get_dialog_message(context)),
    )
    return True


def _resolve_guide_path(strategy: SaveStrategy) -> Optional[str]:
    if isinstance(strategy, PyAutoGuiSaveStrategy):
        return PYAUTOGUI_GUIDE_PATH
    if isinstance(strategy, ClickermannSaveStrategy):
        return CLICKERMANN_GUIDE_PATH
    return None
