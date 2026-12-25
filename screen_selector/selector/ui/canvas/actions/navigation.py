"""Navigation.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions.selection import _active_subject
from screen_selector.selector.ui.canvas.adapters.source_navigation import navigate_object_source


def update_view_for_selection(
    controller: CanvasController, element_id_obj: Optional[str]
):
    """Refresh canvas after selection from an external panel and show locator."""
    element_id = str(element_id_obj) if element_id_obj is not None else None
    if navigate_object_source(controller, "element", element_id,
                              lambda: update_view_for_selection(controller, element_id)):
        return
    if element_id is None:
        controller.selection_navigation.stop(emit_finished=False)
        controller._clear_selection_locator()
        controller.select_element_on_canvas(None)
        return

    controller.select_element_on_canvas(element_id)
    controller.update_view()
    active_subject = _active_subject(controller)
    current_selected_id = (
        active_subject.id
        if active_subject.kind == SelectionSubjectKind.ELEMENT
        else None
    )
    if str(current_selected_id or "") != element_id:
        logger.debug(
            "CanvasController: selection navigation skipped because element %s is no longer selected.",
            element_id,
        )
        return
    controller._navigate_selection_locator_into_view(element_id)


def select_element_on_canvas(
    controller: CanvasController, element_id_obj: Optional[str]
):
    """
    Slot for handling element selection requests coming from outside Canvas,
    for example from the InfoPanel tree view.
    """
    element_id = str(element_id_obj) if element_id_obj is not None else None
    if navigate_object_source(controller, "element", element_id,
                              lambda: update_view_for_selection(controller, element_id)):
        return
    active_subject = _active_subject(controller)
    current_selected_id = (
        active_subject.id
        if active_subject.kind == SelectionSubjectKind.ELEMENT
        else None
    )

    if element_id == current_selected_id:
        logger.debug(
            f"CanvasController: Element {element_id} is already selected. No changes."
        )
        return

    if element_id is None:
        controller.selection_navigation.stop(emit_finished=False)
        controller._clear_selection_locator()
        if current_selected_id is not None:
            controller.set_selection_subject(SelectionSubject.none())
            logger.debug(
                "CanvasController: Selection cleared from all elements on an external request (None)."
            )
            controller.update_view()
        else:
            logger.debug(
                "CanvasController: There were no selected elements, deselection requested (None). No changes."
            )
        return

    # Check that the element exists
    if controller.elements_cache.get(element_id):
        if not controller.is_element_visible(element_id):
            if current_selected_id is not None:
                controller.set_selection_subject(SelectionSubject.none())
            logger.warning(
                "CanvasController: hidden element %s was selected from outside; "
                "canvas selection was cleared.",
                element_id,
            )
            controller.update_view()
            return
        controller.selected_feature_id = None
        controller.hover_feature_id = None
        controller.feature_selected_on_canvas.emit(None)
        controller.set_selection_subject(SelectionSubject.element(element_id))
        logger.debug(
            f"CanvasController: Element {element_id} selected on an external request."
        )
        controller.update_view()
    else:
        logger.warning(
            f"CanvasController: Attempt to select a nonexistent element ID '{element_id}' on an external request."
        )
        # Optionally: clear the selection if the currently selected element has become invalid
        if current_selected_id is not None and not controller.elements_cache.get(
            current_selected_id
        ):
            controller.set_selection_subject(SelectionSubject.none())
            controller.update_view()


def select_feature_on_canvas(controller, feature_id_obj) -> None:
    feature_id = str(feature_id_obj) if feature_id_obj is not None else None
    if navigate_object_source(controller, "feature", feature_id,
                              lambda: select_feature_on_canvas(controller, feature_id)):
        return
    if controller.feature_controller:
        controller.feature_controller.select_feature(feature_id)


def navigate_selection_locator_into_view(
    controller: CanvasController, element_id: str
) -> bool:
    if not controller.view:
        logger.error(
            "CanvasController: cannot navigate to selected element %s; canvas view is unavailable.",
            element_id,
        )
        return False
    scroll_area = getattr(
        controller.main_window_logic, "active_scroll_area", None
    ) or getattr(controller.main_window_logic, "scroll_area", None)
    if scroll_area is None:
        logger.error(
            "CanvasController: cannot navigate to selected element %s; main window has no scroll_area.",
            element_id,
        )
        return False
    animated = controller.selection_navigation.navigate_to_element(
        view=controller.view,
        scroll_area=scroll_area,
        element_id=element_id,
        on_finished=lambda element_id=element_id: controller._start_selection_locator_pulse(
            element_id
        ),
    )
    if not animated:
        controller._start_selection_locator_pulse(element_id)
    return animated


def start_selection_locator_pulse(
    controller: CanvasController, element_id: str
) -> None:
    active_subject = _active_subject(controller)
    current_selected_id = (
        active_subject.id
        if active_subject.kind == SelectionSubjectKind.ELEMENT
        else None
    )
    if str(current_selected_id or "") != str(element_id or ""):
        return
    if controller.view and hasattr(controller.view, "start_selection_locator"):
        controller.view.start_selection_locator(element_id, pulse=True)
        return
    logger.error(
        "CanvasController: cannot show selection locator; canvas view is missing start_selection_locator()."
    )


def clear_selection_locator(controller: CanvasController) -> None:
    if controller.view and hasattr(controller.view, "start_selection_locator"):
        controller.view.start_selection_locator(None, pulse=False)
