from __future__ import annotations

import logging

from PySide6.QtWidgets import QMessageBox

logger = logging.getLogger(__name__)


def delete_selected_element(handler) -> None:
    """Удаляет текущий выбранный элемент с подтверждением пользователя."""
    selected_id = handler.main_window_ref.selection_manager.selected_element_id
    if not selected_id:
        logger.debug(
            "ActionHandler: Попытка удаления элемента, но ни один элемент не выбран."
        )
        QMessageBox.information(
            handler.main_window_ref,
            handler.main_window_ref.tr("Информация"),
            handler.main_window_ref.tr("Элемент для удаления не выбран."),
        )
        return

    logger.info("ActionHandler: Запрос на удаление элемента с ID: %s", selected_id)
    reply = QMessageBox.question(
        handler.main_window_ref,
        handler.main_window_ref.tr("Удаление элемента"),
        f"Вы уверены, что хотите удалить элемент '{selected_id}'?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if reply == QMessageBox.StandardButton.No:
        logger.info(
            "ActionHandler: Удаление элемента %s отменено пользователем.", selected_id
        )
        return

    handler.main_window_ref.selection_manager.remove_element(selected_id)
    handler.main_window_ref.info_panel_controller.refresh_element_tree()
    handler.main_window_ref.canvas_controller.update_view()
    handler.main_window_ref.update_status_bar(f"Элемент {selected_id} удален.")
    logger.info("ActionHandler: Элемент %s успешно удален.", selected_id)
    handler.main_window_ref.mark_dirty()
    handler.main_window_ref.canvas_controller.data_manager.trigger_auto_save()


def toggle_magnifier(handler) -> None:
    """Переключает состояние лупы."""
    logger.debug("Действие: Переключить лупу")
    if not handler.main_window_ref:
        logger.error("Ссылка на главное окно отсутствует в MainWindowActions.")
        return

    if not handler.main_window_ref.ui_manager:
        logger.warning("UI Manager не инициализирован, лупа может не работать корректно.")
        return

    visible = handler.main_window_ref.ui_manager.is_magnifier_visible()
    handler.main_window_ref.ui_manager.toggle_magnifier(not visible)
    if visible:
        logger.info("Лупа выключена через действие.")
    else:
        logger.info("Лупа включена через действие.")
