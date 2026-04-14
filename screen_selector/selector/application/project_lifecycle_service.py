from __future__ import annotations

import logging
import os

from PySide6.QtWidgets import QMessageBox

logger = logging.getLogger(__name__)


def initiate_new_project(handler) -> None:
    """Запрашивает скриншот и запускает создание нового проекта."""
    if handler.main_window_ref.unsaved_changes:
        reply = QMessageBox.question(
            handler.main_window_ref,
            handler.main_window_ref.tr("Новый проект"),
            "Есть несохраненные изменения. Продолжить создание нового проекта (изменения будут потеряны)?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.No:
            return

    logger.info("Запрос на создание нового проекта через скриншот.")
    handler.main_window_ref.screenshot_service.request_new_project_screenshot()


def handle_new_project_screenshot(handler, pixmap) -> None:
    """Обрабатывает готовый скриншот для нового проекта."""
    logger.debug("ActionHandler: _handle_new_project_screenshot - Начало")
    handler.main_window_ref.canvas_controller.set_base_image(pixmap)
    logger.debug(
        "ActionHandler: _handle_new_project_screenshot - Базовое изображение установлено"
    )

    handler.main_window_ref.selection_manager.clear_all_data()
    logger.debug(
        "ActionHandler: _handle_new_project_screenshot - Данные selection_manager очищены"
    )

    handler.main_window_ref.info_panel_controller.clear_all_displays()
    logger.debug("ActionHandler: _handle_new_project_screenshot - InfoPanel очищен")
    handler.main_window_ref.info_panel_controller.refresh_element_tree()
    logger.debug(
        "ActionHandler: _handle_new_project_screenshot - Дерево элементов InfoPanel обновлено"
    )

    handler.main_window_ref.update_status_bar("Новый проект создан. Скриншот обновлен.")
    if hasattr(handler.main_window_ref, "update_current_project_label"):
        handler.main_window_ref.update_current_project_label(None)
    handler.main_window_ref.mark_clean()
    handler.main_window_ref.showNormal()
    handler.main_window_ref.activateWindow()
    logger.info("Обработан скриншот для нового проекта.")
    logger.debug(
        "ActionHandler: _handle_new_project_screenshot - Окно нормализовано и активировано"
    )


def handle_annotation_screenshot(handler, pixmap, filepath: str) -> None:
    """Обрабатывает готовый скриншот для обновления фона."""
    logger.debug("ActionHandler: _handle_annotation_screenshot - Путь: %s", filepath)
    handler.main_window_ref.canvas_controller.set_base_image(pixmap)
    handler.main_window_ref.last_annotation_screenshot_path = filepath
    handler.main_window_ref.update_status_bar(
        f"Фон обновлен. Скриншот: {os.path.basename(filepath)}"
    )
    handler.main_window_ref.showNormal()
    handler.main_window_ref.activateWindow()
    logger.info("Обработан скриншот для обновления фона: %s", filepath)
