"""Element annotations.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import is_open_path

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import area_membership, history


def on_main_annotation_changed(controller: InfoPanelController, new_text: str):
    if controller.current_selected_element_id:
        if not controller._require_object_unlocked(
            "element",
            controller.current_selected_element_id,
            "edit_element_annotation",
        ):
            return
        element = controller.selection_manager.get_element_by_id(
            controller.current_selected_element_id
        )
        if element and element.description_human != new_text:
            controller.update_element_main_annotation(element.id, new_text)


def on_main_annotation_voice_requested(controller: InfoPanelController) -> None:
    element_id = str(controller.current_selected_element_id or "").strip()
    if not element_id:
        return
    controller.main_window.ui_manager.start_voice_annotation(
        preferred_element_id=element_id
    )


def on_element_markup_type_changed(
    controller: InfoPanelController,
    type_catalog_id: str,
    type_id: str,
) -> None:
    element_id = str(controller.current_selected_element_id or "").strip()
    if not element_id:
        logger.error(
            "InfoPanelController: markup type picker changed without selected element."
        )
        return
    element = None
    getter = getattr(
        getattr(controller, "selection_manager", None), "get_element_by_id", None
    )
    if callable(getter):
        element = getter(element_id)
    if isinstance(element, ScreenElement):
        if str(type_id or "").upper() == "SELECTION_AREA" and is_open_path(element):
            area_membership.tell_that_a_line_is_not_an_area(controller)
            controller._update_view_for_selected_element(element_id)
            return
        confirm = getattr(controller, "_confirm_markup_type_change", None)
        if callable(confirm) and not confirm(
            element,
            type_catalog_id=str(type_catalog_id or ""),
            type_id=str(type_id or ""),
        ):
            controller._update_view_for_selected_element(element_id)
            return
    applied = controller.apply_element_type_from_semantic_command(
        element_id,
        "",
        type_catalog_id=str(type_catalog_id or ""),
        type_id=str(type_id or ""),
        reason="info_panel_type_picker",
    )
    if not applied:
        logger.error(
            "InfoPanelController: failed to apply markup type picker value "
            "element=%s catalog=%s type_id=%s",
            element_id,
            type_catalog_id,
            type_id,
        )
    controller._update_view_for_selected_element(element_id)


def confirm_markup_type_change(
    controller: InfoPanelController,
    element: ScreenElement,
    *,
    type_catalog_id: str,
    type_id: str,
) -> bool:
    current_catalog = str(getattr(element, "type_catalog_id", "") or "").strip()
    current_type = str(getattr(element, "type_id", "") or "").strip()
    next_catalog = str(type_catalog_id or "").strip()
    next_type = str(type_id or "").strip()
    if (current_catalog, current_type) == (next_catalog, next_type):
        return False
    if not current_catalog and not current_type:
        return True
    active_catalog = active_markup_type_catalog_for_owner(controller).catalog_id
    current_is_foreign = bool(current_catalog and current_catalog != active_catalog)
    next_is_active_or_generic = not next_catalog or next_catalog == active_catalog
    if not current_is_foreign or not next_is_active_or_generic:
        return True
    before = f"{current_catalog}:{current_type}" if current_catalog else "generic"
    after = f"{next_catalog}:{next_type}" if next_catalog else "generic"
    reply = QMessageBox.question(
        controller.view,
        QCoreApplication.translate(
            "InfoPanelController", "Преобразовать foreign type?"
        ),
        QCoreApplication.translate(
            "InfoPanelController",
            "Текущий тип принадлежит другому каталогу:\n"
            "{before}\n\n"
            "Новый тип:\n"
            "{after}\n\n"
            "Преобразование будет записано в историю semantic command.",
        ).format(before=before, after=after),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    confirmed = reply == QMessageBox.StandardButton.Yes
    logger.info(
        "InfoPanelController: foreign markup type conversion preview "
        "element=%s before=%s after=%s confirmed=%s",
        getattr(element, "id", ""),
        before,
        after,
        confirmed,
    )
    return confirmed


def update_element_main_annotation(
    controller: InfoPanelController, element_id: str, new_text: str
):
    return controller._run_canvas_element_mutation(
        (str(element_id or "").strip(),),
        lambda: controller._update_element_main_annotation_without_history(
            element_id,
            new_text,
        ),
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить аннотацию элемента"),
    )


def update_element_main_annotation_without_history(
    controller: InfoPanelController,
    element_id: str,
    new_text: str,
):
    """Updates the main text annotation of an element and updates the UI."""
    element = controller.selection_manager.get_element_by_id(element_id)
    if element:
        if element.description_human != new_text:
            element.description_human = new_text
            # If the currently selected element matches, update the display in InfoPanelView
            if controller.current_selected_element_id == element_id:
                controller.view.set_main_annotation_display(new_text)

            history.mark_dirty_for_legacy_host(controller)
    else:
        logger.warning(
            f"update_element_main_annotation: Element {element_id} not found."
        )
