"""Subject menu responsibility: areas."""

from __future__ import annotations
from ui_common import notifications

from .component import MenuComponent
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMenu
from screen_selector.selector.domain.selection_area import (
    is_structural_selection_area,
    unmark_selection_area,
)
from screen_selector.selector.ui.context_menu import add_owned_submenu
import logging

logger = logging.getLogger(__name__)


class AreasMenuActions(MenuComponent):
    def __init__(self, context, notifications, policy):
        super().__init__(context)
        self.notifications = notifications
        self.policy = policy

    def _add_selection_area_actions(self, menu: QMenu, area_id: str) -> None:
        area_menu = add_owned_submenu(
            menu,
            QCoreApplication.translate(
                "ElementContextMenuController", "Структурная область"
            ),
        )
        refresh_action = area_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Обновить состав"
            )
        )
        refresh_action.triggered.connect(
            lambda _checked=False, aid=area_id: self._refresh_selection_area(aid)
        )
        attach_all_action = area_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Привязать всё внутри"
            )
        )
        attach_all_action.triggered.connect(
            lambda _checked=False, aid=area_id: self._attach_all_to_selection_area(aid)
        )
        area_menu.addSeparator()
        convert_action = area_menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Преобразовать в рамку изображения"
            )
        )
        convert_action.triggered.connect(
            lambda _checked=False, aid=area_id: self._convert_selection_area_to_frame(
                aid
            )
        )

    def _refresh_selection_area(self, area_id: str) -> None:
        owner = self.context
        if not self.policy._ensure_unlocked("element", [area_id]):
            return
        owner.on_selection_area_refresh_requested()

    def _attach_all_to_selection_area(self, area_id: str) -> None:
        owner = self.context
        if not self.policy._ensure_unlocked("element", [area_id]):
            return
        service = owner._selection_area_service()
        attach_all = getattr(service, "attach_all_candidates", None)
        if not callable(attach_all):
            logger.error(
                "ElementContextMenuController: selection-area attach-all API missing."
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Область недоступна"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис управления составом области не подключен.",
                ),
            )
            return
        attach_all(area_id, reason="info_panel_context_attach_all")
        self.notifications._mark_graph_changed()

    def _convert_selection_area_to_frame(self, area_id: str) -> None:
        owner = self.context
        if not self.policy._ensure_unlocked("element", [area_id]):
            return
        element = getattr(owner.selection_manager, "elements", {}).get(
            str(area_id or "")
        )
        if not is_structural_selection_area(element):
            logger.error(
                "ElementContextMenuController: area conversion target missing: %s.",
                area_id,
            )
            return
        unmark_selection_area(element)
        self.notifications._mark_graph_changed()

    def _add_frame_capture_actions(self, menu: QMenu, element_id: str) -> None:
        owner = self.context
        main_window = getattr(owner, "main_window", None)
        capture_controller = getattr(
            main_window, "frame_bound_series_capture_controller", None
        )
        if capture_controller is None:
            logger.error(
                "ElementContextMenuController: frame-bound capture controller is missing for image element %s.",
                element_id,
            )
            unavailable_action = menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Захват кадров недоступен"
                )
            )
            unavailable_action.setEnabled(False)
            return
        can_capture, reason = capture_controller.can_capture(element_id)
        recording = capture_controller.is_recording(element_id)
        capture_current = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Захватить текущий кадр"
            )
        )
        capture_current.setEnabled(can_capture and (not recording))
        capture_current.setToolTip(reason)
        capture_current.triggered.connect(
            lambda _checked=False, eid=element_id: capture_controller.capture_current(
                eid
            )
        )
        if recording:
            record_action = menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Остановить запись серии"
                )
            )
            record_action.triggered.connect(
                lambda _checked=False, eid=element_id: capture_controller.stop(eid)
            )
        else:
            record_action = menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Записать серию из рамки"
                )
            )
            record_action.setEnabled(can_capture)
            record_action.setToolTip(reason)
            record_action.triggered.connect(
                lambda _checked=False, eid=element_id: capture_controller.start(eid)
            )
        captures = capture_controller.captures_for_area(element_id)
        show_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController",
                "Показать захваченные кадры на таймлайне",
            )
        )
        show_action.setEnabled(bool(captures))
        show_action.triggered.connect(
            lambda _checked=False, eid=element_id: capture_controller.set_active_area(
                eid
            )
        )
        menu.addSeparator()
