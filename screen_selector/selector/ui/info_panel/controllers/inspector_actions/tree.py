"""Tree.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import selection


def refresh_dataset_areas(controller: InfoPanelController):
    """Project changed dataset bindings without rebuilding text editors."""
    from screen_selector.selector.ui.info_panel.dataset_projection import inspector_objects

    canvas = controller.main_window.canvas_controller
    elements = controller.selection_manager.elements
    features = canvas.visible_features_map()
    edges = controller._edges_map()
    projection = inspector_objects(elements, features, edges)
    controller.view.dataset_areas.set_objects(
        projection.dataset_areas, projection.dataset_features, elements, edges,
        datasets=projection.datasets,
        hidden_elements=controller._hidden_element_ids_for_tree(),
        hidden_features=set(canvas.hidden_feature_ids),
    )
    # A background CV publication replaces the canonical element without
    # changing selection. Refresh its result cards, leaving text editors alone.
    if controller.view._details_subject_kind == "element":
        element = elements.get(controller.current_selected_element_id)
        if element is not None:
            controller.view.update_image_series_display(
                controller._build_image_series_cards(element)
            )


def update_tree_display(controller: InfoPanelController):
    if not controller.selection_manager:
        logger.error(
            "InfoPanelController: cannot update element tree without selection_manager."
        )
        return
    elements_data = controller.selection_manager.elements
    selected_id = (
        getattr(controller, "current_selected_element_id", None)
        or controller._canvas_selected_element_id()
    )
    _update_tree_projection(
        controller, elements_data, selected_id, controller._features_for_subject_views()
    )


def _update_tree_projection(
    controller: InfoPanelController,
    elements_data: dict,
    selected_id: str | None,
    features_data: dict,
) -> None:
    """Refresh every inspector projection from the same current document data."""
    canvas = getattr(controller.main_window, "canvas_controller", None)
    controller.view.update_element_tree_display(
        elements_data,
        selected_id,
        hidden_element_ids=controller._hidden_element_ids_for_tree(),
        hidden_feature_ids=set(getattr(canvas, "hidden_feature_ids", set())),
        tree_module_statuses=controller._tree_module_statuses_for_tree(),
        edges_data=controller._edges_map(),
        features_data=features_data,
        feature_statuses=controller._feature_statuses_for_subject_views(features_data),
    )


def hidden_element_ids_for_tree(controller: InfoPanelController) -> set[str]:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is None:
        return set()
    getter = getattr(canvas, "hidden_element_ids_for_tree", None)
    if callable(getter):
        try:
            return {str(item) for item in getter()}
        except Exception:
            logger.exception(
                "InfoPanelController: failed to read hidden element ids from canvas."
            )
            return set()
    hidden = getattr(canvas, "hidden_element_ids", set())
    if isinstance(hidden, (set, list, tuple)):
        return {str(item) for item in hidden}
    logger.error(
        "InfoPanelController: canvas hidden_element_ids has invalid type: %s",
        type(hidden).__name__,
    )
    return set()


def tree_module_statuses_for_tree(controller: InfoPanelController) -> dict[str, dict]:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is None:
        return {}
    getter = getattr(canvas, "tree_modules_for_project", None)
    if not callable(getter):
        return {}
    try:
        entries = getter() or []
    except Exception:
        logger.exception(
            "InfoPanelController: failed to read tree module registry from canvas."
        )
        return {}
    statuses: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        root_id = str(entry.get("root_element_id") or "")
        if root_id:
            statuses[root_id] = dict(entry)
    return statuses


def clear_all_displays(controller: InfoPanelController):
    """Clears all displays in the information panel (tree and details)."""
    logger.debug("InfoPanelController: Clearing all displays.")
    controller.current_selected_element_id = None
    controller.current_selected_feature_id = None
    controller.current_selected_match_id = None
    controller._selection_area_basket_element_ids.clear()
    controller._selection_area_basket_feature_ids.clear()
    controller.view.clear_all_ui()  # Use the new method from MainInfoPanelView
    controller._update_selection_area_basket_ui()
    controller.element_selected_in_panel.emit(None)  # Notify that there is no selection
    controller.feature_selected_in_panel.emit(None)


def refresh_element_tree(
    controller: InfoPanelController, select_element_id: Optional[str] = None
):
    """Updates the element tree from the current GraphManager state."""
    logger.debug("InfoPanelController: Updating the element tree.")
    selection.refresh_feature_operation_result(controller)
    if not controller.selection_manager:
        logger.error(
            "InfoPanelController: GraphManager (selection_manager) is not initialized."
        )
        controller.view.update_element_tree_display(
            {},
            None,
            hidden_element_ids=set(),
            tree_module_statuses={},
            edges_data={},
        )  # Clear the tree
        return

    # Get the element dictionary directly from the GraphManager attribute
    # GraphManager.elements is Dict[str, ScreenElement]
    all_elements_dict = controller.selection_manager.elements

    # logger.debug(f"InfoPanelController: Received {len(all_elements_dict)} elements for the tree.")
    current_selected_id = controller._canvas_selected_element_id()
    visible_features = controller._features_for_subject_views()
    selected_feature_id = str(
        controller.current_selected_feature_id
        or getattr(
            getattr(controller.main_window, "canvas_controller", None),
            "selected_feature_id",
            "",
        )
        or ""
    ).strip()
    if selected_feature_id and selected_feature_id not in visible_features:
        logger.info(
            "InfoPanelController: clearing feature focus hidden by active "
            "selector mode feature=%s",
            selected_feature_id,
        )
        controller.current_selected_feature_id = None
        controller.current_selected_match_id = None
        controller.view.clear_feature_details_panel()
        focused_subject_getter = getattr(
            controller.view,
            "persisted_focused_subject",
            None,
        )
        focused_kind, _focused_id = (
            focused_subject_getter()
            if callable(focused_subject_getter)
            else (None, None)
        )
        if focused_kind == SelectionSubjectKind.FEATURE.value:
            controller.view.clear_persisted_focused_element_id()
        selected_feature_id = ""
    _update_tree_projection(
        controller, all_elements_dict, current_selected_id, visible_features
    )

    if selected_feature_id and selected_feature_id in visible_features and not select_element_id:
        controller.view.select_feature_in_tree_display(selected_feature_id)
        controller._sync_selection_set_to_tree()
        return

    if (
        not select_element_id
        and not controller._canvas_selected_element_id()
        and controller._restore_persisted_subject_focus(all_elements_dict)
    ):
        controller._sync_selection_set_to_tree()
        return

    # If select_element_id was passed, select it in the tree
    if select_element_id and select_element_id in all_elements_dict:
        controller.current_selected_feature_id = None
        controller.view.select_element_in_tree_display(select_element_id, emit_signal=False)
        # We also need to make sure the details panel is updated for this element
        controller._update_view_for_selected_element(select_element_id)
    elif not select_element_id and not controller._canvas_selected_element_id():
        # If no ID was passed and the active subject is empty, clear the details
        if controller.current_selected_element_id:
            controller.current_selected_element_id = None
            controller.element_selected_in_panel.emit(None)
        controller.view.clear_details_panel()
    elif select_element_id is None and controller._canvas_selected_element_id():
        selected_id_from_gm = controller._canvas_selected_element_id()
        if selected_id_from_gm in all_elements_dict:
            controller.view.select_element_in_tree_display(selected_id_from_gm, emit_signal=False)
            controller._update_view_for_selected_element(selected_id_from_gm)
        else:
            logger.warning(
                f"InfoPanelController: Element {selected_id_from_gm} (active subject) not found in the element dictionary. Clearing details."
            )
            if (
                controller.current_selected_element_id
            ):  # Reset if something was selected
                controller.current_selected_element_id = None
                controller.element_selected_in_panel.emit(None)
            controller.view.clear_details_panel()
    controller._sync_selection_set_to_tree()


def restore_persisted_element_focus(
    controller: InfoPanelController, elements_data: dict
) -> bool:
    return restore_persisted_element_subject_focus(
        controller,
        elements_data,
    )


def restore_persisted_subject_focus(
    controller: InfoPanelController, elements_data: dict
) -> bool:
    getter = getattr(controller.view, "persisted_focused_subject", None)
    subject_kind = None
    subject_id = None
    if callable(getter):
        subject_kind, subject_id = getter()
    subject_kind = str(subject_kind or "").strip()
    subject_id = str(subject_id or "").strip()
    if not subject_kind:
        getter = getattr(controller.view, "persisted_focused_element_id", None)
        subject_id = str((getter() if callable(getter) else "") or "").strip()
        subject_kind = "element" if subject_id else ""
    if not subject_kind or not subject_id:
        return False
    if subject_kind == "element":
        return restore_persisted_element_subject_focus(
            controller,
            elements_data,
        )
    if subject_kind == "feature":
        return restore_persisted_feature_focus(
            controller,
            subject_id,
        )
    if subject_kind == "edge":
        return restore_persisted_edge_focus(
            controller,
            subject_id,
        )
    logger.error(
        "InfoPanelController: unsupported persisted focused subject kind=%s id=%s",
        subject_kind,
        subject_id,
    )
    return False


def restore_persisted_element_subject_focus(
    controller: InfoPanelController, elements_data: dict
) -> bool:
    getter = getattr(controller.view, "persisted_focused_element_id", None)
    focused_id = getter() if callable(getter) else None
    focused_id = str(focused_id or "").strip()
    if not focused_id:
        return False
    if focused_id not in elements_data:
        logger.info(
            "InfoPanelController: persisted focused element is missing; "
            "clearing saved focus element_id=%s",
            focused_id,
        )
        clearer = getattr(controller.view, "clear_persisted_focused_element_id", None)
        if callable(clearer):
            clearer()
        return False

    element = controller.selection_manager.get_element_by_id(focused_id)
    if not isinstance(element, ScreenElement):
        logger.error(
            "InfoPanelController: persisted focused element cannot be resolved "
            "from selection_manager element_id=%s",
            focused_id,
        )
        return False

    logger.info(
        "InfoPanelController: restoring persisted focused element %s",
        focused_id,
    )
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is None or not hasattr(canvas, "set_selection_subject"):
        logger.error("InfoPanelController: canvas selection state is unavailable")
        return False
    canvas.set_selection_subject(SelectionSubject.element(focused_id))

    controller.current_selected_element_id = focused_id
    if canvas is not None:
        updater = getattr(canvas, "update_view_for_selection", None)
        if callable(updater):
            updater(focused_id)
        elif hasattr(canvas, "update_view"):
            canvas.update_view()

    controller.view.select_element_in_tree_display(focused_id, emit_signal=False)
    controller._update_view_for_selected_element(focused_id)
    return True


def restore_persisted_feature_focus(
    controller: InfoPanelController, feature_id: str
) -> bool:
    feature_id = str(feature_id or "").strip()
    features = controller._features_map()
    if not feature_id:
        return False
    if feature_id not in features:
        logger.error(
            "InfoPanelController: persisted focused feature is missing; "
            "clearing saved focus feature_id=%s",
            feature_id,
        )
        clearer = getattr(controller.view, "clear_persisted_focused_element_id", None)
        if callable(clearer):
            clearer()
        return False
    canvas = getattr(controller.main_window, "canvas_controller", None)
    selector = getattr(canvas, "select_feature_on_canvas", None)
    if callable(selector):
        selector(feature_id)
    else:
        if canvas is not None:
            setattr(canvas, "selected_feature_id", feature_id)
            subject_setter = getattr(canvas, "set_selection_subject", None)
            if callable(subject_setter):
                subject_setter(SelectionSubject.feature(feature_id))
    controller.update_for_new_feature_selection(feature_id)
    return True


def restore_persisted_edge_focus(controller: InfoPanelController, edge_id: str) -> bool:
    edge_id = str(edge_id or "").strip()
    edges = controller._edges_map()
    if not edge_id:
        return False
    if edge_id not in edges:
        logger.error(
            "InfoPanelController: persisted focused edge is missing; "
            "clearing saved focus edge_id=%s",
            edge_id,
        )
        clearer = getattr(controller.view, "clear_persisted_focused_element_id", None)
        if callable(clearer):
            clearer()
        return False
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(canvas, "selected_edge_id", edge_id)
        subject_setter = getattr(canvas, "set_selection_subject", None)
        if callable(subject_setter):
            subject_setter(SelectionSubject.edge(edge_id))
        updater = getattr(canvas, "update_view", None)
        if callable(updater):
            updater()
    controller.update_for_new_edge_selection(edge_id)
    return True
