"""Relations.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.authoring.relation_labels import (
    format_edge_endpoint as format_authoring_edge_endpoint,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    choose_dataset_area_relation,
    relation_for_dataset_choice,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import history, subject_data
from .subject_data import _subject_sort_key


def _choose_dataset_area_relation(
    controller: InfoPanelController, element_ids, *, force_prompt=False
):
    elements = subject_data.elements_map(controller)
    return choose_dataset_area_relation(
        parent=getattr(controller, "view", None),
        elements=(elements.get(str(item)) for item in element_ids),
        settings_manager=getattr(
            getattr(controller, "main_window", None), "settings_manager", None
        ),
        force_prompt=force_prompt,
    )


def relation_service(controller: InfoPanelController):
    canvas = getattr(controller.main_window, "canvas_controller", None)
    service = getattr(
        getattr(canvas, "edge_controller", None),
        "relation_service",
        None,
    )
    if isinstance(service, RelationService):
        return service
    graph_manager = getattr(canvas, "graph_manager", None)
    if graph_manager is None:
        return None
    elements_map = getattr(canvas, "elements_map", {})
    if not isinstance(elements_map, dict):
        elements_map = getattr(graph_manager, "elements", {})
    if not isinstance(elements_map, dict):
        elements_map = {}
    return RelationService(
        graph_manager=graph_manager,
        elements_map=elements_map,
        features_map=controller._features_map(),
        mutation_guard=canvas.require_objects_unlocked,
        feature_profile_owner=controller.main_window,
    )


def on_edge_description_changed(controller: InfoPanelController, new_text: str) -> None:
    edge_id = controller.current_selected_edge_id
    if edge_id:
        controller.update_edge_description(edge_id, new_text)


def on_edge_type_changed(controller: InfoPanelController, edge_type_value: str) -> None:
    edge_id = controller.current_selected_edge_id
    if not edge_id:
        return
    edge = controller._edges_map().get(str(edge_id or ""))
    if not isinstance(edge, Edge):
        logger.warning("on_edge_type_changed: relation %s not found.", edge_id)
        return
    if not controller._require_object_unlocked("edge", edge.id, "edit_edge_type"):
        return
    edge_type = EdgeType.from_string(str(edge_type_value or ""))
    if edge.edge_type == edge_type:
        return
    if edge_type == EdgeType.HIERARCHY and not edge.is_element_pair:
        logger.error("edge_hierarchy_requires_elements: edge=%s", edge.id)
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Недопустимый тип связи"),
            QCoreApplication.translate(
                "InfoPanelController", "Иерархия доступна только между элементами."
            ),
        )
        controller.update_for_new_edge_selection(edge.id)
        return
    relation_service = controller._relation_service()
    updater = getattr(relation_service, "set_edge_type", None)
    choice = _choose_dataset_area_relation(
        controller,
        (
            endpoint.id
            for endpoint in (edge.source, edge.target)
            if endpoint.kind == SelectionSubjectKind.ELEMENT
        ),
        force_prompt=True,
    )
    if choice is None:
        controller.update_for_new_edge_selection(edge.id)
        return
    edge_type, properties = relation_for_dataset_choice(
        choice,
        edge.source,
        edge.target,
        edge_type,
        subject_data.elements_map(controller),
        edge.properties,
    )

    def apply_edge_type():
        if callable(updater):
            result = updater(edge.id, edge_type, properties=properties)
        else:
            result = None
        if not isinstance(result, Edge):
            return result
        canvas = getattr(controller.main_window, "canvas_controller", None)
        if canvas and hasattr(canvas, "update_view"):
            canvas.update_view()
        if canvas and getattr(canvas, "data_manager", None):
            canvas.data_manager.trigger_auto_save()
        history.mark_dirty_for_legacy_host(controller)
        return result

    updated = history.run_canvas_edge_mutation(
        controller,
        edge,
        apply_edge_type,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить тип связи"),
        target_edge_type=edge_type,
    )
    if not isinstance(updated, Edge):
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Связь не изменена"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Проверьте конечные точки, блокировки и активный режим.",
            ),
        )
        controller.update_for_new_edge_selection(edge.id)
        return
    controller.update_for_new_edge_selection(updated.id)


def on_edge_endpoint_repoint_requested(
    controller: InfoPanelController,
    endpoint_role: str,
    subject_kind: str,
    subject_id: str,
) -> None:
    edge_id = controller.current_selected_edge_id
    if not edge_id:
        return
    edge = controller._edges_map().get(str(edge_id or ""))
    if not isinstance(edge, Edge):
        logger.warning(
            "on_edge_endpoint_repoint_requested: relation %s not found.",
            edge_id,
        )
        return
    try:
        endpoint = EdgeEndpoint(
            str(subject_kind or "").strip(),
            str(subject_id or "").strip(),
        )
    except (TypeError, ValueError) as exc:
        logger.error(
            "InfoPanelController: invalid repoint endpoint role=%s kind=%s id=%s error=%s",
            endpoint_role,
            subject_kind,
            subject_id,
            exc,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Связь не изменена"),
            QCoreApplication.translate(
                "InfoPanelController", "Выбранная конечная точка связи недопустима."
            ),
        )
        return
    from screen_selector.selector.ui.authoring.frames.relations import (apply_repoint)

    canvas = controller.main_window.canvas_controller
    updated = apply_repoint(canvas, edge.id, endpoint_role, endpoint)
    if not isinstance(updated, Edge):
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Связь не изменена"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Проверьте конечные точки, блокировки и активный режим.",
            ),
        )
        controller.update_for_new_edge_selection(edge.id)
        return
    controller.update_for_new_edge_selection(updated.id)


def update_edge_description(
    controller: InfoPanelController, edge_id: str, new_text: str
) -> None:
    edge = controller._edges_map().get(str(edge_id or ""))
    controller._run_canvas_edge_mutation(
        edge if isinstance(edge, Edge) else None,
        lambda: controller._update_edge_description_without_history(edge_id, new_text),
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить описание связи"),
    )


def update_edge_description_without_history(
    controller: InfoPanelController,
    edge_id: str,
    new_text: str,
) -> None:
    edge = controller._edges_map().get(str(edge_id or ""))
    if not isinstance(edge, Edge):
        logger.warning("update_edge_description: relation %s not found.", edge_id)
        return
    if not controller._require_object_unlocked(
        "edge", edge.id, "edit_edge_description"
    ):
        return
    text = str(new_text or "").strip()
    if edge.description == text:
        return
    canvas = getattr(controller.main_window, "canvas_controller", None)
    relation_service = controller._relation_service()
    updater = getattr(relation_service, "update_edge_description", None)
    if callable(updater):
        updater(edge.id, text)
    else:
        edge.description = text
    if canvas and hasattr(canvas, "update_view"):
        canvas.update_view()
    if canvas and getattr(canvas, "data_manager", None):
        canvas.data_manager.trigger_auto_save()
    history.mark_dirty_for_legacy_host(controller)


def format_edge_endpoint(controller: InfoPanelController, endpoint) -> str:
    if endpoint.kind == "dataset_model":
        from screen_selector.selector.ui.info_panel.dataset_projection import inspector_objects

        projection = inspector_objects(controller._elements_map(), controller._features_map(), controller._edges_map())
        reference = projection.datasets.get(endpoint.id)
        from screen_selector.selector.domain.dataset_relations import logical_binding
        from screen_selector.selector.ui.info_panel.dataset_model_status import dataset_model_status

        binding = next((logical_binding(edge, role) for edge in controller._edges_map().values()
                        for role in ("source", "target") if getattr(edge, role) == endpoint), None)
        status = dataset_model_status(controller.main_window, binding) if binding else ""
        label = QCoreApplication.translate("CanvasAuthoring", "Датасет · будущая модель") + ": " + (reference.name if reference else endpoint.id)
        return label + ("\n" + status if status else "")
    return format_authoring_edge_endpoint(
        endpoint,
        elements=controller._elements_map(),
        features=controller._features_map(),
        edges=controller._edges_map(),
    )


def edge_endpoint_options(
    controller: InfoPanelController,
) -> list[tuple[str, str, str]]:
    options: list[tuple[str, str, str]] = []
    for element_id, element in sorted(
        controller._elements_map().items(),
        key=lambda item: _subject_sort_key(item[0]),
    ):
        if not isinstance(element, ScreenElement):
            continue
        endpoint = EdgeEndpoint.element(element_id)
        options.append(
            (
                SelectionSubjectKind.ELEMENT.value,
                endpoint.id,
                controller._format_edge_endpoint(endpoint),
            )
        )
    for feature_id, feature in sorted(
        controller._features_map().items(),
        key=lambda item: (
            _subject_sort_key(getattr(item[1], "display_id", "")),
            str(getattr(item[1], "name", "") or ""),
            str(item[0]),
        ),
    ):
        if feature is None:
            continue
        endpoint = EdgeEndpoint.feature(feature_id)
        options.append(
            (
                SelectionSubjectKind.FEATURE.value,
                endpoint.id,
                controller._format_edge_endpoint(endpoint),
            )
        )
    from screen_selector.selector.ui.canvas.dataset_relation_actions import dataset_bindings

    for dataset_id, binding in sorted(dataset_bindings(controller.main_window).items()):
        options.append((
            "dataset_model", dataset_id,
            QCoreApplication.translate("CanvasAuthoring", "Датасет · будущая модель") + ": " + binding["name"],
        ))
    return options
