"""Selection.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication

from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner
from screen_selector.selector.application.mode_feature_profiles import (
    selector_mode_for_owner,
)
from screen_selector.selector.domain.features import FeatureMatch
from screen_selector.selector.domain.models import Edge
from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.selection_area import is_structural_selection_area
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


def on_edge_selected_from_graph(controller: InfoPanelController, edge_id: str) -> None:
    edge_id = str(edge_id or "").strip()
    edge = controller._edges_map().get(edge_id)
    if not isinstance(edge, Edge):
        logger.error(
            "InfoPanelController: graph selected unknown edge id: %s",
            edge_id,
        )
        return
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setter = getattr(canvas, "set_selection_subject", None)
        if callable(setter):
            setter(SelectionSubject.edge(edge_id))
        else:
            logger.error(
                "InfoPanelController: canvas does not support typed edge selection."
            )
        updater = getattr(canvas, "update_view", None)
        if callable(updater):
            updater()
    if controller.current_selected_edge_id != edge_id:
        controller.update_for_new_edge_selection(edge_id)


def on_element_selected_from_tree(
    controller: InfoPanelController, element_id: Optional[str]
):  # element_id is now Optional[str]
    if not element_id:
        controller.current_selected_element_id = None
        clearer = getattr(controller.view, "clear_persisted_focused_element_id", None)
        if callable(clearer):
            clearer()
        controller.view.clear_details_panel()
        controller._update_selection_area_basket_ui()
        controller.element_selected_in_panel.emit(
            None
        )  # Notify MainWindow that the selection was canceled
        return

    controller.current_selected_element_id = element_id
    controller.element_selected_in_panel.emit(element_id)  # Re-emit for MainWindow
    if hasattr(controller.view, "select_element_in_graph_display"):
        controller.view.select_element_in_graph_display(element_id)
    if hasattr(controller.view, "show_elements_tab"):
        controller.view.show_elements_tab()
    controller._update_view_for_selected_element(
        element_id
    )  # Update the details for the selected element


def on_tree_selection_set_requested(
    controller: InfoPanelController, payload: object
) -> None:
    if not isinstance(payload, dict):
        logger.error(
            "InfoPanelController: invalid tree SelectionSet payload: %r",
            payload,
        )
        return
    canvas = getattr(controller.main_window, "canvas_controller", None)
    setter = getattr(canvas, "set_selection_set", None)
    if not callable(setter):
        logger.error("InfoPanelController: Canvas SelectionSet API is unavailable.")
        return
    anchor_id = str(payload.get("anchor_id") or "").strip()
    anchor_kind = str(payload.get("anchor_kind") or "").strip()
    anchor = None
    if anchor_id and anchor_kind == "feature":
        anchor = SelectionSubject.feature(anchor_id)
    elif anchor_id and anchor_kind == "element":
        anchor = SelectionSubject.element(anchor_id)
    kwargs = dict(
        element_ids=list(payload.get("element_ids") or ()),
        feature_ids=list(payload.get("feature_ids") or ()),
        anchor=anchor,
        reason="element_tree_extended_selection",
    )
    if "subjects" in payload:
        typed_subjects = []
        for item in payload.get("subjects") or ():
            if not isinstance(item, dict):
                continue
            subject_id = str(item.get("id") or "").strip()
            subject_kind = str(item.get("kind") or "").strip()
            if subject_kind == "element" and subject_id:
                typed_subjects.append(SelectionSubject.element(subject_id))
            elif subject_kind == "feature" and subject_id:
                typed_subjects.append(SelectionSubject.feature(subject_id))
        kwargs["subjects"] = typed_subjects
    setter(**kwargs)


def on_element_visibility_toggled_from_tree(
    controller: InfoPanelController,
    element_id: str,
    visible: bool,
) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is None or not hasattr(canvas, "set_element_branch_visibility"):
        logger.error(
            "InfoPanelController: cannot toggle element visibility; "
            "canvas_controller.set_element_branch_visibility is unavailable."
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Скрытие недоступно"),
            QCoreApplication.translate(
                "InfoPanelController",
                "CanvasController не поддерживает скрытие элементов. "
                "Подробности записаны в лог.",
            ),
        )
        return

    # Canvas resolves descendants and feature owners from the current document.
    changed = bool(
        canvas.set_element_branch_visibility(
            [str(element_id or "")],
            bool(visible),
        )
    )
    if not changed:
        logger.debug(
            "InfoPanelController: element visibility toggle made no changes: "
            "element=%s visible=%s",
            element_id,
            visible,
        )


def on_feature_visibility_toggled_from_graph(
    controller: InfoPanelController,
    feature_id: str,
    visible: bool,
) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    setter = getattr(canvas, "set_feature_visibility", None)
    if not callable(setter):
        logger.error("Feature visibility API is unavailable for graph action.")
        return
    if not setter([str(feature_id or "")], bool(visible)):
        logger.error(
            "Feature visibility was not changed: feature=%s visible=%s",
            feature_id,
            visible,
        )


def on_feature_selected_from_tree(
    controller: InfoPanelController, feature_id: Optional[str]
) -> None:
    if not feature_id:
        controller.current_selected_feature_id = None
        clearer = getattr(controller.view, "clear_persisted_focused_element_id", None)
        if callable(clearer):
            clearer()
        controller.view.clear_feature_details_panel()
        controller._update_selection_area_basket_ui()
        controller.feature_selected_in_panel.emit(None)
        return
    controller.current_selected_feature_id = feature_id
    controller.feature_selected_in_panel.emit(feature_id)
    controller.update_for_new_feature_selection(feature_id)


def on_element_feature_clicked(
    controller: InfoPanelController, feature_id: str
) -> None:
    controller.on_feature_selected_from_tree(feature_id)


def on_feature_relation_selected(controller: InfoPanelController, edge_id: str) -> None:
    controller.on_edge_selected_from_graph(edge_id)


def on_feature_relation_endpoint_selected(
    controller: InfoPanelController, subject: object
) -> None:
    if getattr(subject, "kind", None) == "dataset_model":
        controller.view.show_dataset_reference(subject.id)
        return
    if not isinstance(subject, SelectionSubject):
        logger.error(
            "InfoPanelController: invalid relation endpoint selection: %r",
            subject,
        )
        return
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if subject.kind == SelectionSubjectKind.ELEMENT:
        if controller.selection_manager.get_element_by_id(subject.id) is None:
            logger.error(
                "InfoPanelController: relation endpoint element is missing: %s",
                subject.id,
            )
            return
        selector = getattr(canvas, "select_element_on_canvas", None)
        if not callable(selector):
            logger.error(
                "InfoPanelController: canvas cannot select relation "
                "element endpoint."
            )
            return
        selector(subject.id)
        if controller.current_selected_element_id != subject.id:
            try:
                controller.update_for_new_selection(subject.id)
            except Exception:
                logger.exception(
                    "InfoPanelController: failed to refresh element relation endpoint"
                )
        return
    if subject.kind == SelectionSubjectKind.FEATURE:
        if controller._features_map().get(subject.id) is None:
            logger.error(
                "InfoPanelController: relation endpoint feature is missing: %s",
                subject.id,
            )
            return
        selector = getattr(canvas, "select_feature_on_canvas", None)
        if not callable(selector):
            logger.error(
                "InfoPanelController: canvas cannot select relation "
                "feature endpoint."
            )
            return
        selector(subject.id)
        if controller.current_selected_feature_id != subject.id:
            try:
                controller.update_for_new_feature_selection(subject.id)
            except Exception:
                logger.exception(
                    "InfoPanelController: failed to refresh feature relation endpoint"
                )
        return
    logger.error(
        "InfoPanelController: unsupported relation endpoint kind: %s",
        subject.kind.value,
    )


def on_show_all_features_from_element_requested(
    controller: InfoPanelController,
) -> None:
    if hasattr(controller.view, "show_element_tree_tab"):
        controller.view.show_element_tree_tab()
    elif hasattr(controller.view, "show_elements_tab"):
        controller.view.show_elements_tab()


def update_for_new_selection(
    controller: InfoPanelController, element_id: Optional[str]
):  # element_id is already Optional[str]
    """Called when an element is selected from outside the panel (for example, on Canvas)."""
    controller.current_selected_element_id = element_id
    controller.current_selected_match_id = None
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(canvas, "selected_feature_match_id", None)
    if element_id:
        controller.view.select_feature_in_tree_display(None)
        controller.view.clear_feature_details_panel()
        if hasattr(controller.view, "show_elements_tab"):
            controller.view.show_elements_tab()
    # Reflect an already committed Canvas selection without emitting another
    # user selection back into the coordinator and rebuilding details twice.
    controller.view.select_element_in_tree_display(
        element_id, emit_signal=False
    )  # This will select the element in the tree
    element = (
        controller.selection_manager.get_element_by_id(element_id)
        if element_id else None
    )
    dataset_areas = getattr(controller.view, "dataset_areas", None)
    if (
        element is not None
        and is_dataset_area(element)
        and dataset_areas is not None
        and dataset_areas.contains_element(element.id)
    ):
        # The tree selection already scrolled the dataset area and rebuilt its
        # relation summary. Only switch the details surface and tab now.
        controller.view.clear_details_panel()
        controller.view.show_dataset_tab()
        controller._update_selection_area_basket_ui()
        return
    controller._update_view_for_selected_element(
        element_id
    )  # And will update the other panel details


def update_for_selection_subject(
    controller: InfoPanelController, subject: object
) -> None:
    if isinstance(subject, SelectionSubject):
        resolved = subject
    else:
        resolved = SelectionSubject.none()
    if resolved.kind == SelectionSubjectKind.ELEMENT:
        controller.update_for_new_selection(resolved.id or None)
        return
    if resolved.kind == SelectionSubjectKind.FEATURE:
        controller.update_for_new_feature_selection(resolved.id or None)
        return
    if resolved.kind == SelectionSubjectKind.EDGE:
        controller.update_for_new_edge_selection(resolved.id or None)
        return
    controller.current_selected_element_id = None
    controller.current_selected_feature_id = None
    controller.current_selected_match_id = None
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(canvas, "selected_feature_match_id", None)
    controller.view.select_element_in_tree_display(None, emit_signal=False)
    controller.view.select_feature_in_tree_display(None)
    controller.view.clear_details_panel()
    controller.view.clear_feature_details_panel()


def update_for_new_edge_selection(
    controller: InfoPanelController, edge_id: Optional[str]
) -> None:
    controller.current_selected_edge_id = edge_id
    controller.current_selected_match_id = None
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(canvas, "selected_feature_match_id", None)
    controller.view.select_element_in_tree_display(None, emit_signal=False)
    controller.view.select_feature_in_tree_display(None)
    controller.view.clear_feature_details_panel()
    graph_selector = getattr(controller.view, "select_edge_in_graph_display", None)
    if callable(graph_selector):
        graph_selector(edge_id)
    setter = getattr(controller.view, "set_focused_subject", None)
    if callable(setter):
        setter("edge", edge_id)

    edge = controller._edges_map().get(str(edge_id or ""))
    if not isinstance(edge, Edge):
        controller.view.clear_details_panel()
        return

    controller.view.show_elements_tab()
    controller.view.set_edge_data(
        edge,
        source_text=controller._format_edge_endpoint(edge.source),
        target_text=controller._format_edge_endpoint(edge.target),
        endpoint_options=controller._edge_endpoint_options(),
    )
    controller.view.image_series.update_list([])
    controller.view.show_subject_details("edge")


def update_for_new_feature_selection(
    controller: InfoPanelController, feature_id: Optional[str]
) -> None:
    controller.current_selected_feature_id = feature_id
    match_ids = [match.id for match in controller._matches_for_feature(feature_id)]
    if controller.current_selected_match_id not in match_ids:
        controller.current_selected_match_id = match_ids[0] if match_ids else None
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(
            canvas, "selected_feature_match_id", controller.current_selected_match_id
        )
    if feature_id:
        controller.view.select_element_in_tree_display(None, emit_signal=False)
        if hasattr(controller.view, "show_elements_tab"):
            controller.view.show_elements_tab()
    controller.view.select_feature_in_tree_display(feature_id)
    if feature_id:
        controller.view.show_subject_details("feature")
    feature = controller._features_map().get(feature_id or "")
    controller.view.set_feature_data(
        feature,
        controller._feature_json_preview(feature),
        controller._feature_asset_previews(feature),
        controller._matches_for_feature(feature_id),
        controller.current_selected_match_id,
        controller._relations_for_feature(feature_id),
        controller._issues_for_feature(feature_id),
        controller._active_feature_selector_mode(),
    )
    controller._update_selection_area_basket_ui()


def refresh_feature_operation_result(controller: InfoPanelController) -> None:
    setter = getattr(controller.view, "set_feature_operation_result", None)
    if not callable(setter):
        logger.error(
            "InfoPanelController: feature operation result view API is unavailable."
        )
        return
    canvas = getattr(controller.main_window, "canvas_controller", None)
    history = getattr(canvas, "feature_operation_history", None)
    if not isinstance(history, list) or not history:
        setter(None)
        return
    setter(history[-1])


def update_feature_description(
    controller: InfoPanelController, feature_id: str, new_text: str
) -> None:
    feature = controller._features_map().get(str(feature_id or ""))
    if not feature:
        logger.warning(
            "update_feature_description: Feature %s not found.",
            feature_id,
        )
        return
    text = str(new_text or "").strip()
    if feature.description_human != text:
        controller._update_feature_fields(
            feature.id,
            description_human=text,
        )
    else:
        controller.update_for_new_feature_selection(feature.id)


def active_feature_selector_mode(controller: InfoPanelController) -> str:
    return selector_mode_for_owner(
        controller,
        context="InfoPanelController.feature_mode",
    ).value


def update_feature_match_description(
    controller: InfoPanelController, match_id: str, new_text: str
) -> None:
    match = controller._feature_matches_map().get(str(match_id or ""))
    if not isinstance(match, FeatureMatch):
        logger.warning(
            "update_feature_match_description: Match %s not found.",
            match_id,
        )
        return
    text = str(new_text or "").strip()
    if match.description_human != text:
        controller.current_selected_match_id = match.id
        controller._update_feature_match(
            match.id,
            description_human=text,
        )
    if controller.current_selected_feature_id:
        controller.update_for_new_feature_selection(
            controller.current_selected_feature_id
        )


def update_view_for_selected_element(
    controller: InfoPanelController, element_id: Optional[str]
):
    """Updates the details panel (properties, image series) for the specified element."""
    controller.current_selected_element_id = (
        element_id  # Update the controller state
    )

    logger.debug(
        f"_update_view_for_selected_element: element ID = {controller.current_selected_element_id}"
    )
    if not controller.current_selected_element_id:
        logger.debug(
            "_update_view_for_selected_element: No element selected, calling clear_details_panel."
        )
        controller.view.clear_details_panel()
        controller._update_selection_area_basket_ui()
        return

    element = controller.selection_manager.get_element_by_id(
        controller.current_selected_element_id
    )
    if element:
        if is_dataset_area(element):
            if not controller.view.dataset_areas.contains_element(element.id):
                controller.update_tree_display()
            controller.view.show_dataset_area(element.id)
            controller._update_selection_area_basket_ui()
            return
        show_ordinary = getattr(controller.view, "show_ordinary_element_tab", None)
        if callable(show_ordinary):
            show_ordinary()
        is_structural_area = is_structural_selection_area(element)
        try:
            controller.view.details_group.setTitle(
                QCoreApplication.translate("InfoPanelController", "Структурная область")
                if is_structural_area
                else QCoreApplication.translate(
                    "InfoPanelController", "Детали элемента"
                )
            )
        except Exception:
            pass
        # Get the OmniParser data from properties
        ui_label = element.properties.get("ui_label", "")
        ui_class = element.properties.get("ui_class", "")
        ui_info = ui_label
        if ui_class:
            ui_info = f"{ui_label} [{ui_class}]" if ui_label else f"[{ui_class}]"

        # Update the data: main annotation, OCR text and UI Label
        if is_structural_area:
            child_count = len(getattr(element, "children_ids", []) or [])
            feature_count = sum(
                1
                for feature in controller._features_map().values()
                if str(getattr(feature, "owner_element_id", "") or "")
                == str(element.id)
            )
            ui_info = QCoreApplication.translate(
                "InfoPanelController",
                "структурный контейнер; дочерних элементов={children}; "
                "признаков={features}",
            ).format(
                children=child_count,
                features=feature_count,
            )
        controller.view.element_properties.set_element_data(
            element.description_human or "",
            element.ocr_text or "",
            ui_info,
            markup_type_catalog=active_markup_type_catalog_for_owner(
                controller
            ).to_dict(),
            current_type_catalog_id=str(getattr(element, "type_catalog_id", "") or ""),
            current_type_id=str(getattr(element, "type_id", "") or ""),
        )
        # Show the OCR field only if there is OCR text
        controller.view.element_properties.show_ocr_field(bool(element.ocr_text))
        # Show the UI Label field only if there is OmniParser data
        controller.view.element_properties.show_ui_label_field(
            bool(ui_label or ui_class or is_structural_area)
        )

        # Update the features summary for the element
        element_features = [
            feature
            for feature in controller._features_map().values()
            if str(getattr(feature, "owner_element_id", "") or "") == str(element.id)
        ]
        if hasattr(controller.view, "element_features_summary"):
            controller.view.element_features_summary.set_features(element_features)
        # self.view.update_properties_display(element.properties) # TODO: Implement if a detailed display is needed
        image_series_data = controller._build_image_series_cards(element)
        controller.view.update_image_series_display(image_series_data)
        logger.debug(
            f"_update_view_for_selected_element: Element {element.id} found, showing element details."
        )
        controller.view.show_subject_details("element")
        try:
            controller.view.details_group.setTitle(
                QCoreApplication.translate("InfoPanelController", "Структурная область")
                if is_structural_area
                else QCoreApplication.translate(
                    "InfoPanelController", "Детали элемента"
                )
            )
            controller.view.set_selection_area_actions_state(
                selected=True,
                is_area=is_structural_area,
            )
            controller._update_selection_area_basket_ui()
        except Exception:
            logger.debug(
                "InfoPanelController: failed to update selection area action state",
                exc_info=True,
            )
    else:
        logger.debug(
            f"_update_view_for_selected_element: Element {controller.current_selected_element_id} NOT found, calling clear_details_panel."
        )
        controller.view.clear_details_panel()
        controller._update_selection_area_basket_ui()
        logger.warning(
            f"_update_view_for_selected_element: Element {controller.current_selected_element_id} not found."
        )


def on_canvas_selection_set_changed(
    controller: InfoPanelController, payload: object
) -> None:
    if not isinstance(payload, dict):
        logger.warning(
            "InfoPanelController: invalid canvas multi-subject payload: %r",
            payload,
        )
        return
    element_ids = [
        str(item or "").strip()
        for item in payload.get("element_ids", []) or []
        if str(item or "").strip()
    ]
    feature_ids = [
        str(item or "").strip()
        for item in payload.get("feature_ids", []) or []
        if str(item or "").strip()
    ]
    controller._selection_area_basket_element_ids = element_ids
    controller._selection_area_basket_feature_ids = feature_ids
    tree_setter = getattr(controller.view, "set_selection_set_in_tree_display", None)
    if callable(tree_setter):
        tree_setter(
            {
                "element_ids": element_ids,
                "feature_ids": feature_ids,
            }
        )
    logger.info(
        "InfoPanelController: selection area basket synced from canvas "
        "multi-selection elements=%s features=%s",
        element_ids,
        feature_ids,
    )
    controller._update_selection_area_basket_ui()


def sync_selection_set_to_tree(controller: InfoPanelController) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    getter = getattr(canvas, "selection_set_payload", None)
    payload = getter() if callable(getter) else getattr(canvas, "multi_subjects", {})
    setter = getattr(controller.view, "set_selection_set_in_tree_display", None)
    if callable(setter):
        setter(payload if isinstance(payload, dict) else {})
