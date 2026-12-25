from __future__ import annotations

from ui_common import notifications
from ui_common.interaction_policy import is_simplified_mode

import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.application.element_resource_lifecycle import (
    cleanup_removed_element_resources,
)

logger = logging.getLogger(__name__)


def _delete_selection_set_if_present(handler, canvas_controller) -> bool:
    """Route Delete to the canonical blue SelectionSet before the active anchor."""
    state_getter = getattr(canvas_controller, "selection_set_action_state", None)
    deleter = getattr(canvas_controller, "delete_selection_set", None)
    if not callable(state_getter) or not callable(deleter):
        return False
    state = state_getter()
    count = int(state.get("count", 0) or 0)
    if count < 1:
        return False
    if int(state.get("delete_conflict_count", 0) or 0):
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Набор нельзя удалить"),
            QCoreApplication.translate('ElementActionService', "В синем наборе есть заблокированные или устаревшие объекты."),
        )
        return True
    reply = QMessageBox.StandardButton.Yes
    if not is_simplified_mode(getattr(handler.main_window_ref, "settings_manager", None)):
        reply = QMessageBox.question(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Удаление набора"),
            QCoreApplication.translate('ElementActionService',
                "Удалить выбранный набор ({count}): элементов — {elements}, "
                "признаков — {features}?"
            ).format(
                count=count,
                elements=int(state.get("element_count", 0) or 0),
                features=int(state.get("feature_count", 0) or 0),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
    if reply != QMessageBox.StandardButton.Yes:
        return True
    try:
        changed = bool(deleter())
    except Exception:
        logger.exception("ActionHandler: atomic SelectionSet delete failed.")
        changed = False
    if not changed:
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Не удалось удалить набор"),
            QCoreApplication.translate('ElementActionService', "Набор не был изменён. Проверьте блокировки и журнал ошибок."),
        )
        return True
    info_panel = getattr(handler.main_window_ref, "info_panel_controller", None)
    refresh_tree = getattr(info_panel, "refresh_element_tree", None)
    if callable(refresh_tree):
        refresh_tree()
    update_view = getattr(canvas_controller, "update_view", None)
    if callable(update_view):
        update_view()
    status_bar = getattr(handler.main_window_ref, "update_status_bar", None)
    if callable(status_bar):
        status_bar(QCoreApplication.translate('ElementActionService', "Набор из {count} объектов удалён.").format(count=count))
    data_manager = getattr(canvas_controller, "data_manager", None)
    trigger_auto_save = getattr(data_manager, "trigger_auto_save", None)
    if callable(trigger_auto_save):
        trigger_auto_save()
    return True


def delete_selected_element(handler) -> None:
    """Deletes the currently selected element after user confirmation."""
    canvas_controller = getattr(handler.main_window_ref, "canvas_controller", None)
    if _delete_selection_set_if_present(handler, canvas_controller):
        return
    selection_subject = getattr(canvas_controller, "selection_subject", None)
    selected_feature_id = None
    if getattr(selection_subject, "kind", None) == SelectionSubjectKind.FEATURE:
        selected_feature_id = getattr(selection_subject, "id", None)
    if not selected_feature_id:
        selected_feature_id = getattr(canvas_controller, "selected_feature_id", None)
    if selected_feature_id:
        logger.info(
            "ActionHandler: Request to delete primitive feature with ID: %s",
            selected_feature_id,
        )
        reply = QMessageBox.StandardButton.Yes
        if not is_simplified_mode(getattr(handler.main_window_ref, "settings_manager", None)):
            reply = QMessageBox.question(
                handler.main_window_ref,
                QCoreApplication.translate('ElementActionService', "Удаление признака"),
                QCoreApplication.translate('ElementActionService', "Вы уверены, что хотите удалить признак '{feature_id}'?").format(
                    feature_id=selected_feature_id
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        if reply != QMessageBox.StandardButton.Yes:
            return
        result = (
            canvas_controller.delete_selected_feature()
            if canvas_controller
            else None
        )
        if result:
            handler.main_window_ref.info_panel_controller.refresh_element_tree()
            handler.main_window_ref.update_status_bar(
                QCoreApplication.translate(
                    "ElementActionService",
                    "Признак {feature_id} удален: связей {relations}, совпадений {matches}."
                ).format(
                    feature_id=selected_feature_id,
                    relations=len(
                        getattr(result, "removed_relation_ids", ()) or ()
                    ),
                    matches=len(
                        getattr(result, "removed_match_ids", ()) or ()
                    ),
                )
            )
            return
        error = str(getattr(result, "error", "") or "unknown_error")
        logger.error(
            "ActionHandler: feature deletion failed feature=%s error=%s",
            selected_feature_id,
            error,
        )
        handler.main_window_ref.update_status_bar(
            QCoreApplication.translate(
                "ElementActionService",
                "Удаление признака не выполнено: {error}.",
            ).format(
                error=error,
            )
        )
        return

    subject = handler.main_window_ref.canvas_controller.selection_subject
    selected_id = subject.id if subject.kind.value == "element" else None
    if not selected_id:
        logger.debug(
            "ActionHandler: Attempted to delete an element, but no element is selected."
        )
        notifications.information(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Информация"),
            QCoreApplication.translate('ElementActionService', "Элемент для удаления не выбран."),
        )
        return

    if canvas_controller is None:
        logger.error("ActionHandler: canvas controller is missing during deletion.")
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate("ElementActionService", "Ошибка удаления"),
            QCoreApplication.translate(
                "ElementActionService",
                "Контроллер холста недоступен. Подробности записаны в лог.",
            ),
        )
        return
    if not canvas_controller.require_element_delete_unlocked(selected_id):
        logger.warning(
            "ActionHandler: deletion blocked for locked element %s", selected_id
        )
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ElementActionService", "Объект заблокирован"
            ),
            QCoreApplication.translate(
                "ElementActionService",
                "Разблокируйте элемент и связанные объекты перед удалением.",
            ),
        )
        return

    logger.info("ActionHandler: Request to delete element with ID: %s", selected_id)
    reply = QMessageBox.StandardButton.Yes
    if not (
        is_simplified_mode(getattr(handler.main_window_ref, "settings_manager", None))
        and callable(getattr(canvas_controller, "remove_element", None))
    ):
        reply = QMessageBox.question(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Удаление элемента"),
            QCoreApplication.translate('ElementActionService', "Вы уверены, что хотите удалить элемент '{element_id}'?").format(
                element_id=selected_id
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
    if reply != QMessageBox.StandardButton.Yes:
        logger.info(
            "ActionHandler: Deletion of element %s cancelled by the user.", selected_id
        )
        return

    try:
        if callable(getattr(canvas_controller, "remove_element", None)):
            canvas_controller.remove_element(selected_id)
            removed = True
        else:
            removed = bool(
                handler.main_window_ref.selection_manager.remove_element(selected_id)
            )
    except Exception:
        logger.exception("ActionHandler: element deletion failed: %s", selected_id)
        removed = False
    if not removed:
        logger.error("ActionHandler: element deletion failed: %s", selected_id)
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ElementActionService', "Ошибка удаления"),
            QCoreApplication.translate('ElementActionService', "Элемент не был удален. Подробности записаны в лог."),
        )
        return
    cleanup_result = None
    if not callable(getattr(canvas_controller, "remove_element", None)):
        cleanup_result = cleanup_removed_element_resources(
            handler.main_window_ref,
            selected_id,
        )
    if cleanup_result is not None and not cleanup_result.success:
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ElementActionService",
                "Ресурсы элемента удалены не полностью",
            ),
            QCoreApplication.translate(
                "ElementActionService",
                "Рамка удалена, но часть связанных CV-ресурсов удалить не удалось. Подробности записаны в лог."
            ),
        )
    # CanvasController.remove_element performs this membership update inside
    # the same canonical project command.  Keep the legacy fallback for hosts
    # that still expose only SelectionManager.remove_element.
    if not callable(getattr(canvas_controller, "remove_element", None)):
        membership_service = getattr(
            canvas_controller,
            "selection_area_service",
            None,
        )
        if membership_service is None:
            logger.error(
                "ActionHandler: selection area service missing after deleting element %s.",
                selected_id,
            )
        else:
            membership_service.detach_features_from_removed_owner(
                selected_id,
                reason="element_action_delete",
            )
    handler.main_window_ref.info_panel_controller.refresh_element_tree()
    handler.main_window_ref.canvas_controller.update_view()
    handler.main_window_ref.update_status_bar(
        QCoreApplication.translate('ElementActionService', "Элемент {element_id} удален.").format(element_id=selected_id)
    )
    logger.info("ActionHandler: Element %s deleted successfully.", selected_id)
    if (
        getattr(handler.main_window_ref, "project_undo_service", None) is None
        or not callable(getattr(canvas_controller, "remove_element", None))
    ):
        handler.main_window_ref.mark_dirty()
    handler.main_window_ref.canvas_controller.data_manager.trigger_auto_save()


def toggle_magnifier(handler) -> None:
    """Toggles the magnifier state."""
    logger.debug("Action: Toggle magnifier")
    if not handler.main_window_ref:
        logger.error("The reference to the main window is missing in MainWindowActions.")
        return

    if not handler.main_window_ref.ui_manager:
        logger.warning("UI Manager is not initialized, the magnifier may not work correctly.")
        return

    visible = handler.main_window_ref.ui_manager.is_magnifier_visible()
    handler.main_window_ref.ui_manager.toggle_magnifier(not visible)
    if visible:
        logger.info("Magnifier turned off by an action.")
    else:
        logger.info("Magnifier turned on by an action.")
