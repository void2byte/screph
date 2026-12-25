"""Subject menu responsibility: mutations."""

from __future__ import annotations
from ui_common import notifications
from ui_common.interaction_policy import is_simplified_mode

from .component import MenuComponent
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QMessageBox
from screen_selector.selector.domain.selection_area import (
    is_open_path,
    is_selection_area,
    mark_as_selection_area,
    selection_area_has_image_payload,
)
import logging

logger = logging.getLogger(__name__)


class MutationsMenuActions(MenuComponent):
    def __init__(self, context, labels, notifications, policy):
        super().__init__(context)
        self.labels = labels
        self.notifications = notifications
        self.policy = policy

    def _delete_feature(self, feature_id: str) -> None:
        self._delete_features([feature_id])

    def _delete_features(self, feature_ids: list[str]) -> None:
        owner = self.context
        features = owner._features_map()
        clean_ids = [
            str(feature_id)
            for feature_id in feature_ids
            if str(feature_id or "") in features
        ]
        if not clean_ids:
            return
        if not self.policy._ensure_unlocked("feature", clean_ids):
            return
        feature = features[clean_ids[0]]
        display_name = (
            getattr(feature, "display_name", None)
            or getattr(feature, "name", None)
            or clean_ids[0]
        )
        reply = QMessageBox.StandardButton.Yes
        if not is_simplified_mode(getattr(owner.main_window, "settings_manager", None)):
            reply = QMessageBox.question(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удаление признака"
                ),
                (
                    QCoreApplication.translate(
                        "ElementContextMenuController", "Удалить признак '{name}'?"
                    ).format(name=display_name)
                    if len(clean_ids) == 1
                    else QCoreApplication.translate(
                        "ElementContextMenuController",
                        "Удалить выбранные признаки ({count})?",
                    ).format(count=len(clean_ids))
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        if reply != QMessageBox.StandardButton.Yes:
            return
        canvas = owner.canvas
        if canvas and hasattr(canvas, "delete_feature"):
            removed: list[str] = []
            removed_relations = 0
            removed_matches = 0
            for feature_id in clean_ids:
                result = canvas.delete_feature(feature_id)
                if result:
                    removed.append(feature_id)
                    removed_relations += len(
                        getattr(result, "removed_relation_ids", ()) or ()
                    )
                    removed_matches += len(
                        getattr(result, "removed_match_ids", ()) or ()
                    )
                    logger.info(
                        "ElementContextMenuController: feature deleted: %s result=%s",
                        feature_id,
                        getattr(result, "as_dict", lambda: result)(),
                    )
                    continue
                error = str(getattr(result, "error", "") or "unknown_error")
                logger.error(
                    "ElementContextMenuController: feature deletion failed feature=%s error=%s",
                    feature_id,
                    error,
                )
            if removed:
                owner._set_status(
                    QCoreApplication.translate(
                        "ElementContextMenuController",
                        "Удалено признаков: {count}; связей: {relations}; совпадений: {matches}.",
                    ).format(
                        count=len(removed),
                        relations=removed_relations,
                        matches=removed_matches,
                    )
                )
                self.notifications._mark_graph_changed()
            if len(removed) != len(clean_ids):
                notifications.warning(
                    owner.view,
                    QCoreApplication.translate(
                        "ElementContextMenuController", "Ошибка"
                    ),
                    QCoreApplication.translate(
                        "ElementContextMenuController",
                        "Удалены не все признаки. Подробности записаны в лог.",
                    ),
                )
        else:
            logger.error(
                "ElementContextMenuController: cannot delete feature, canvas missing or no delete_feature method."
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate("ElementContextMenuController", "Ошибка"),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Контроллер удаления признаков недоступен.",
                ),
            )

    def _delete_elements(self, element_ids: list[str]) -> None:
        owner = self.context
        elements = getattr(owner.selection_manager, "elements", {})
        clean_ids = [
            str(element_id)
            for element_id in element_ids
            if str(element_id or "") in elements
        ]
        if not clean_ids:
            return
        if not self.policy._ensure_elements_deletable(clean_ids):
            return
        reply = QMessageBox.StandardButton.Yes
        if not (
            is_simplified_mode(getattr(owner.main_window, "settings_manager", None))
            and callable(getattr(owner.canvas, "remove_element", None))
        ):
            reply = QMessageBox.question(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удаление элементов"
                ),
                (
                    QCoreApplication.translate(
                        "ElementContextMenuController", "Удалить элемент '{element}'?"
                    ).format(element=self.labels._element_menu_label(clean_ids[0]))
                    if len(clean_ids) == 1
                    else QCoreApplication.translate(
                        "ElementContextMenuController",
                        "Удалить выбранные элементы ({count})?",
                    ).format(count=len(clean_ids))
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        if reply != QMessageBox.StandardButton.Yes:
            return
        removed: list[str] = []
        cleanup_errors: list[str] = []
        membership_service = owner._selection_area_service()
        canvas_controller = owner.canvas
        for element_id in clean_ids:
            if element_id not in getattr(owner.selection_manager, "elements", {}):
                continue
            try:
                if callable(getattr(canvas_controller, "remove_element", None)):
                    canvas_controller.remove_element(element_id)
                    removed_ok = True
                else:
                    removed_ok = bool(
                        owner.selection_manager.remove_element(element_id)
                    )
            except Exception:
                logger.exception(
                    "ElementContextMenuController: canonical element deletion failed %s",
                    element_id,
                )
                removed_ok = False
            if removed_ok:
                removed.append(element_id)
                if (
                    not callable(getattr(canvas_controller, "remove_element", None))
                    and membership_service is None
                ):
                    logger.error(
                        "ElementContextMenuController: selection area service missing after deleting element %s.",
                        element_id,
                    )
                elif not callable(getattr(canvas_controller, "remove_element", None)):
                    membership_service.detach_features_from_removed_owner(
                        element_id, reason="info_panel_context_delete"
                    )
            else:
                logger.error(
                    "ElementContextMenuController: failed to delete element %s",
                    element_id,
                )
        if not removed:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Не удалось удалить"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Ни один элемент не был удален. Подробности записаны в лог.",
                ),
            )
            return
        if cleanup_errors:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Ресурсы элементов удалены не полностью",
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Элементы удалены, но часть связанных CV-ресурсов удалить не удалось. Подробности записаны в лог.",
                ),
            )
        self.notifications._mark_graph_changed()
        logger.info(
            "ElementContextMenuController: context elements deleted: %s", removed
        )

    def _set_elements_visibility(self, root_ids: list[str], visible: bool) -> None:
        owner = self.context
        canvas = owner.canvas
        if canvas is None or not hasattr(canvas, "set_element_branch_visibility"):
            logger.error(
                "ElementContextMenuController: cannot set visibility; canvas API missing."
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Скрытие недоступно"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "CanvasController не поддерживает скрытие элементов.",
                ),
            )
            return
        # The same command as the eye icon: descendants and their features.
        canvas.set_element_branch_visibility(root_ids, bool(visible))
        owner.refresh_element_tree()

    def _set_features_visibility(self, feature_ids: list[str], visible: bool) -> None:
        owner = self.context
        ids = [str(item) for item in feature_ids or [] if str(item or "")]
        if not ids:
            logger.error(
                "ElementContextMenuController: feature visibility requested without ids."
            )
            return
        canvas = owner.canvas
        setter = getattr(canvas, "set_feature_visibility", None)
        if not callable(setter):
            logger.error(
                "ElementContextMenuController: cannot set feature visibility; canvas API missing."
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Скрытие недоступно"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "CanvasController не поддерживает скрытие признаков.",
                ),
            )
            return
        changed = bool(setter(ids, bool(visible)))
        if not changed:
            logger.error(
                "ElementContextMenuController: feature visibility was not changed: ids=%s visible=%s",
                ids,
                visible,
            )
        owner.refresh_element_tree()

    def _set_objects_locked(
        self, kind: str, object_ids: list[str], locked: bool
    ) -> None:
        ids = [str(item) for item in object_ids if str(item or "")]
        canvas = self.context.canvas
        setter = getattr(canvas, "set_objects_locked", None)
        if not ids or not callable(setter):
            logger.error(
                "ElementContextMenuController: object lock API unavailable kind=%s ids=%s",
                kind,
                ids,
            )
            notifications.warning(
                self.context.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Блокировка недоступна"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось изменить блокировку. Подробности записаны в лог.",
                ),
            )
            return
        if not setter(kind, ids, bool(locked)):
            logger.error(
                "ElementContextMenuController: object lock was not changed kind=%s ids=%s locked=%s",
                kind,
                ids,
                locked,
            )
            notifications.warning(
                self.context.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Ошибка блокировки"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Блокировка не была изменена. Подробности записаны в лог.",
                ),
            )
            return
        self.context.refresh_element_tree()

    def _detach_feature_owners(self, feature_ids: list[str]) -> None:
        canvas = self.context.canvas
        controller = getattr(canvas, "feature_controller", None)
        detach = getattr(controller, "detach_feature_owner", None)
        if not callable(detach):
            logger.error(
                "ElementContextMenuController: feature owner detach API unavailable."
            )
            notifications.warning(
                self.context.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Операция недоступна"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Не удалось отсоединить владельца. Подробности записаны в лог.",
                ),
            )
            return
        failed = [
            feature_id
            for feature_id in feature_ids
            if not detach(str(feature_id or ""))
        ]
        if failed:
            logger.error(
                "ElementContextMenuController: failed to detach feature owners: %s",
                failed,
            )
            notifications.warning(
                self.context.view,
                QCoreApplication.translate("ElementContextMenuController", "Ошибка"),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Владелец отсоединен не у всех признаков. Подробности записаны в лог.",
                ),
            )
        self.context.refresh_element_tree()

    def _convert_to_selection_areas(self, element_ids: list[str]) -> None:
        owner = self.context
        if not self.policy._ensure_unlocked("element", element_ids):
            return
        candidates = [
            element
            for element_id in element_ids
            if (
                element := getattr(owner.selection_manager, "elements", {}).get(
                    str(element_id or "")
                )
            )
            is not None
            and (not is_selection_area(element))
        ]
        blocked = [
            element.id
            for element in candidates
            if selection_area_has_image_payload(element)
            or any(
                (
                    element.properties.get(key)
                    for key in (
                        "cv_compute_binding",
                        "learning_handoff",
                        "learning_dataset_receipt",
                        "learning_dataset",
                    )
                )
            )
        ]
        if blocked:
            logger.warning(
                "ElementContextMenuController: selection-area conversion blocked for image-bearing elements: %s",
                blocked,
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Преобразование недоступно"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "У рамки есть изображения, назначенные методы CV или импорт в датасет. Создайте отдельный контейнер вокруг неё: данные и связи останутся у исходной рамки.",
                ),
            )
            return
        if any(is_open_path(element) for element in candidates):
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Преобразование недоступно"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Среди выбранного есть незамкнутая линия: она не может стать областью. Создайте контейнер вокруг неё или нарисуйте замкнутый контур.",
                ),
            )
            return
        history_boundary = (
            owner._capture_canvas_project_history_boundary()
            if callable(
                getattr(owner, "_capture_canvas_project_history_boundary", None)
            )
            else (None, None, None)
        )
        for element in candidates:
            if not self._release_frame_capture_element(
                element.id, reason="info_panel_context_convert_to_selection_area"
            ):
                notifications.warning(
                    owner.view,
                    QCoreApplication.translate(
                        "ElementContextMenuController", "Преобразование не выполнено"
                    ),
                    QCoreApplication.translate(
                        "ElementContextMenuController",
                        "Не удалось очистить привязки рамки к кадрам. Подробности записаны в лог.",
                    ),
                )
                return
        converted: list[str] = []
        service = owner._selection_area_service()
        for element in candidates:
            mark_as_selection_area(element)
            converted.append(element.id)
            if service is not None:
                service.mark_membership_stale_for_element(
                    element.id, reason="info_panel_context_convert_to_selection_area"
                )
        if not converted:
            return
        self.notifications._mark_graph_changed()
        if callable(getattr(owner, "_record_canvas_project_history_boundary", None)):
            owner._record_canvas_project_history_boundary(
                *history_boundary, label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Преобразовать элементы в области выделения",
                )
            )
        logger.info(
            "ElementContextMenuController: context elements converted to selection areas: %s",
            converted,
        )

    def _release_frame_capture_element(self, element_id: str, *, reason: str) -> bool:
        controller = getattr(
            self.context.main_window, "frame_bound_series_capture_controller", None
        )
        release = getattr(controller, "release_element", None)
        if not callable(release):
            logger.error(
                "ElementContextMenuController: frame-bound release API missing."
            )
            return False
        return bool(release(element_id, reason=reason))
