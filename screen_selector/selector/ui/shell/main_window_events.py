"""Обработчики событий и служебные операции для MainWindow."""

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.ui.shell.window_state import save_window_state

logger = logging.getLogger(__name__)


def _current_canvas_mode(main_window):
    try:
        return getattr(main_window.canvas_controller.get_mode(), "value", None)
    except Exception:
        return None


def _handle_resize_delete(main_window, event) -> bool:
    if event.key() != Qt.Key.Key_Delete:
        return False
    if _current_canvas_mode(main_window) != "resize":
        return False
    try:
        controller = main_window.canvas_controller.element_controller
        if controller and hasattr(controller, "delete_active_vertex"):
            controller.delete_active_vertex()
            event.accept()
            return True
    except Exception:
        pass
    return False


def _handle_resize_insert_vertex(main_window, event) -> bool:
    if event.key() != Qt.Key.Key_Return:
        return False
    if _current_canvas_mode(main_window) != "resize":
        return False
    try:
        selected_id = main_window.selection_manager.selected_element_id
        element = main_window.selection_manager.get_element_by_id(selected_id)
        if element and getattr(element, "geometry_type", "rect") in {
            "polygon",
            "path",
        }:
            position = main_window.canvas_view.map_widget_to_canvas(
                main_window.canvas_view.mapFromGlobal(QCursor.pos())
            )
            main_window.canvas_controller.element_controller._insert_vertex_on_nearest_edge(
                element, position
            )
            event.accept()
            return True
    except Exception:
        pass
    return False


def _handle_resize_keyboard_navigation(main_window, event) -> bool:
    if _current_canvas_mode(main_window) != "resize":
        return False
    try:
        controller = main_window.canvas_controller.element_controller
        step = 1
        modifiers = (
            event.modifiers()
            if hasattr(event, "modifiers")
            else Qt.KeyboardModifier.NoModifier
        )
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            step = 5
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            step = 10
        if event.key() == Qt.Key.Key_Left:
            controller.nudge_active_vertex(-step, 0)
        elif event.key() == Qt.Key.Key_Right:
            controller.nudge_active_vertex(step, 0)
        elif event.key() == Qt.Key.Key_Up:
            controller.nudge_active_vertex(0, -step)
        elif event.key() == Qt.Key.Key_Down:
            controller.nudge_active_vertex(0, step)
        elif event.key() == Qt.Key.Key_Tab:
            controller.focus_next_vertex()
        elif event.key() == Qt.Key.Key_Backtab:
            controller.focus_prev_vertex()
        elif event.key() == Qt.Key.Key_G:
            controller.toggle_snap_to_grid()
        elif event.key() == Qt.Key.Key_Plus:
            controller.set_grid_size(controller.grid_size + 1)
        elif event.key() == Qt.Key.Key_Minus:
            controller.set_grid_size(max(1, controller.grid_size - 1))
        else:
            return False
        event.accept()
        return True
    except Exception:
        pass
    return False


def handle_key_press(main_window, event) -> bool:
    """Возвращает True, если событие было полностью обработано."""
    if event.key() == Qt.Key.Key_F11:
        main_window.toggle_full_screen_mode()
        event.accept()
        return True
    if event.key() == Qt.Key.Key_Escape and main_window.is_true_fullscreen:
        main_window.toggle_full_screen_mode()
        event.accept()
        return True
    if _handle_resize_delete(main_window, event):
        return True
    if _handle_resize_insert_vertex(main_window, event):
        return True
    if _handle_resize_keyboard_navigation(main_window, event):
        return True
    return False


def handle_mouse_move(main_window, event) -> None:
    """Обновляет позицию лупы, если она включена."""
    if (
        main_window.ui_manager
        and main_window.ui_manager.magnifier_widget
        and main_window.ui_manager.magnifier_widget.isVisible()
    ):
        main_window.ui_manager.update_magnifier_position(event.globalPosition())


def apply_or_save_dirty_cv_panel(main_window) -> None:
    """Применяет несохранённые изменения CV-панели перед сменой состояния окна."""
    try:
        cv_panel = getattr(main_window, "cv_panel_widget", None)
        if cv_panel and hasattr(cv_panel, "apply_or_save_if_dirty"):
            cv_panel.apply_or_save_if_dirty(main_window)
    except Exception:
        pass


def handle_close_event(main_window, event) -> None:
    """Централизованная обработка закрытия MainWindow."""
    logger.info("Запрос на закрытие MainWindow.")
    try:
        main_window.disconnect_voice_annotation_signals()
    except Exception:
        pass

    if main_window.ui_manager:
        main_window.ui_manager.cleanup_resources()
        logger.info("Ресурсы UIManager очищены.")

    apply_or_save_dirty_cv_panel(main_window)
    closing_for_update = bool(getattr(main_window, "_closing_for_update", False))

    if closing_for_update:
        logger.info("MainWindow is closing for update; skipping unsaved changes prompt.")
        event.accept()
    elif main_window.unsaved_changes:
        reply = QMessageBox.question(
            main_window,
            main_window.tr("Подтверждение выхода"),
            main_window.tr(
                "Есть несохраненные изменения. Вы уверены, что хотите выйти?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            logger.info(
                "Выход подтвержден пользователем, несохранённые изменения будут потеряны."
            )
            event.accept()
        else:
            logger.info("Выход отменён пользователем.")
            event.ignore()
    else:
        logger.info("Несохранённых изменений нет. Выход.")
        event.accept()

    if event.isAccepted():
        try:
            save_window_state(main_window)
        except Exception:
            pass


def reset_panels_and_managers(main_window) -> None:
    """Сбрасывает состояние холста и панелей перед загрузкой нового проекта."""
    main_window.selection_manager.clear_selection()
    main_window.selection_manager.elements.clear()
    main_window.selection_manager.next_id_counter = 1

    main_window.canvas_controller.clear_canvas_and_elements()
    main_window.info_panel_controller.clear_all_displays()
    main_window.info_panel_controller.refresh_element_tree()


def refresh_ui(main_window) -> None:
    """Обновляет основные UI-представления после изменений данных."""
    logger.debug(
        "Вызван MainWindow.update_ui(); выполняется обновление дерева и холста."
    )
    main_window.info_panel_controller.refresh_element_tree()
    main_window.canvas_controller.update_view()


def refresh_after_project_load(main_window) -> None:
    """Обновляет панели после полной загрузки проекта."""
    logger.info("MainWindow: Обработка сигнала project_data_loaded.")

    if main_window.info_panel_controller:
        logger.debug("MainWindow: Очистка и обновление InfoPanel.")
        main_window.info_panel_controller.clear_all_displays()
        main_window.info_panel_controller.refresh_element_tree()
    else:
        logger.warning(
            "MainWindow: InfoPanelController не найден, панель информации не обновлена."
        )

    if main_window.canvas_controller:
        logger.debug("MainWindow: Запрос на обновление CanvasView.")
        main_window.canvas_controller.update_view()
    else:
        logger.warning("MainWindow: CanvasController не найден, холст не обновлён.")

    logger.info("MainWindow: Обновление UI после загрузки проекта завершено.")
