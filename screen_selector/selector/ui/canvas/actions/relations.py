"""Relations.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    choose_dataset_area_relation,
    relation_for_dataset_choice,
)
from screph_process.messages import QT_TRANSLATE_NOOP

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions import object_mutations


def relation_service(controller: CanvasController) -> RelationService | None:
    service = getattr(
        getattr(controller, "edge_controller", None),
        "relation_service",
        None,
    )
    if isinstance(service, RelationService):
        return service
    if controller.graph_manager is None:
        return None
    return RelationService(
        graph_manager=controller.graph_manager,
        elements_map=controller.elements_cache,
        features_map=controller.features_cache,
        mutation_guard=controller.require_objects_unlocked,
        feature_profile_owner=controller.main_window_logic,
    )


def add_edge_object(
    controller: CanvasController, edge: Edge, skip_signal: bool = False
):
    if not skip_signal:
        operation = lambda: add_edge_object_without_history(
            controller,
            edge,
            skip_signal=skip_signal,
        )
        gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
        history_id = str(edge.id or "")
        if gateway is not None and history_id:
            gateway.run_mapping_item_mutation(
                "edges_map",
                history_id,
                operation,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать связь"),
            )
        else:
            object_mutations.run_project_mutation(
                controller,
                operation,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать связь"),
            )
        return
    add_edge_object_without_history(
        controller,
        edge,
        skip_signal=skip_signal,
    )


def add_edge_object_without_history(
    controller: CanvasController,
    edge: Edge,
    skip_signal: bool = False,
):
    logger.debug(
        f"CanvasController: Adding edge {edge.id} programmatically. Skip signal: {skip_signal}"
    )
    if controller.edge_controller and hasattr(
        controller.edge_controller, "add_edge_programmatically"
    ):
        controller.edge_controller.add_edge_programmatically(
            edge, skip_signal=skip_signal
        )
    else:
        # Fallback without bypassing relation rules.
        logger.warning(
            "CanvasController: EdgeController has no add_edge_programmatically. Trying RelationService."
        )
        relation_service = controller._relation_service()
        if relation_service is not None:
            relation_service.add_edge_object(edge)
            if not skip_signal:
                controller.elements_changed_signal.emit()
        else:
            logger.error(
                "CanvasController: Cannot add edge. No suitable relation service."
            )
    controller.update_view()


def prompt_choose_dataset_area_relation(
    controller: CanvasController, element_ids: Iterable[str], *, force_prompt=False
):
    return choose_dataset_area_relation(
        parent=getattr(controller, "view", None),
        elements=(controller.elements_cache.get(str(item)) for item in element_ids),
        settings_manager=getattr(
            controller.main_window_logic, "settings_manager", None
        ),
        force_prompt=force_prompt,
    )


def create_subject_relation(
    controller: CanvasController,
    source: SelectionSubject,
    target: SelectionSubject,
    *,
    edge_type: EdgeType = EdgeType.ASSOCIATION,
) -> Edge | None:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    try:
        source_endpoint = EdgeEndpoint(source.kind, source.id)
        target_endpoint = EdgeEndpoint(target.kind, target.id)
    except (TypeError, ValueError):
        source_endpoint = None
        target_endpoint = None
    properties = {}
    if source_endpoint is not None and target_endpoint is not None:
        choice = prompt_choose_dataset_area_relation(
            controller,
            (
                endpoint.id
                for endpoint in (source_endpoint, target_endpoint)
                if endpoint.kind == SelectionSubjectKind.ELEMENT
            ),
        )
        if choice is None:
            return None
        edge_type, properties = relation_for_dataset_choice(
            choice,
            source_endpoint,
            target_endpoint,
            edge_type,
            controller.elements_cache,
        )
    planned_edge = (
        Edge(
            source=source_endpoint,
            target=target_endpoint,
            edge_type=edge_type,
        )
        if source_endpoint is not None and target_endpoint is not None
        else None
    )
    operation = lambda: controller._create_subject_relation_without_history(
        source,
        target,
        edge_type=edge_type,
        edge_id=(planned_edge.id if planned_edge is not None else None),
        properties=properties,
    )
    if gateway is not None:
        history_id = str(planned_edge.id if planned_edge is not None else "")
        result = (
            gateway.run_mapping_item_mutation(
                "edges_map",
                history_id,
                operation,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать связь"),
            )
            if history_id
            else gateway.run(operation, label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать связь"))
        )
        return result if isinstance(result, Edge) else None
    return operation()


def create_subject_relation_without_history(
    controller: CanvasController,
    source: SelectionSubject,
    target: SelectionSubject,
    *,
    edge_type: EdgeType = EdgeType.ASSOCIATION,
    edge_id: str | None = None,
    properties: dict | None = None,
) -> Edge | None:
    try:
        source_endpoint = EdgeEndpoint(source.kind, source.id)
        target_endpoint = EdgeEndpoint(target.kind, target.id)
    except (TypeError, ValueError) as exc:
        logger.error("CanvasController: invalid relation subjects: %s", exc)
        return None
    service = controller._relation_service()
    if service is None:
        logger.error("CanvasController: relation service is unavailable.")
        return None
    created = service.create_edge(
        source_endpoint,
        target_endpoint,
        edge_type=edge_type,
        edge_id=edge_id,
        properties=properties,
    )
    if created is None:
        return None
    controller.edges_changed_signal.emit()
    if controller.data_manager is not None:
        controller.data_manager.trigger_auto_save()
    mark_dirty = getattr(controller.main_window_logic, "mark_dirty", None)
    if (
        callable(mark_dirty)
        and getattr(controller.main_window_logic, "project_undo_service", None) is None
    ):
        mark_dirty()
    controller.update_view()
    return created
