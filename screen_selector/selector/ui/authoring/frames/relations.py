"""Persistent relation gestures and the shared endpoint-reassignment command."""

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.domain.models import EdgeEndpoint
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.dataset_relations import visual_endpoint
from screen_selector.selector.ui.dataset_area_relation_warning import (
    relation_for_dataset_choice,
)
from screen_selector.selector.ui.canvas.dataset_relation_actions import dataset_bindings
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)


@dataclass(frozen=True)
class RepointRequest:
    edge_id: str
    role: str
    revision: str


def begin_chain(controller, subject):
    controller.set_mode("universal")
    edge = controller.edge_controller
    if edge.begin_relation(subject, persistent=True):
        edge.repeat_relation = True
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions",
                "Создать связи подряд: выбирайте целевые области. Esc — закончить.",
            ),
        )


def begin_repoint(controller, edge_id, role):
    edge = controller.edges_map.get(edge_id)
    if edge is None or role not in {"source", "target"}:
        return False
    if not controller.require_objects_unlocked(
        (("edge", edge_id),), operation="repoint_edge_endpoint"
    ):
        return False
    fixed = visual_endpoint(
        edge,
        "target" if role == "source" else "source",
        controller.elements_cache,
        controller.features_cache,
    )
    if fixed is None:
        return False
    controller.set_mode("universal")
    owner = controller.edge_controller
    if not owner.begin_relation(
        SelectionSubject(fixed.kind, fixed.id), persistent=True
    ):
        return False
    owner.repoint_request = RepointRequest(
        edge_id, role, owner.relation_service.revision
    )
    report_block(
        controller,
        QCoreApplication.translate(
            "FrameActions",
            "Переместить конец связи: кликните новую область. Esc — отмена.",
        ),
    )
    return True


def apply_repoint(controller, edge_id, role, endpoint, *, expected_revision=None):
    service = controller._relation_service()
    if service is None or role not in {"source", "target"}:
        return None
    edge = controller.edges_map.get(edge_id)
    revision = service.revision
    if edge is None or (
        expected_revision is not None and revision != expected_revision
    ):
        return None
    generation = controller._project_generation
    endpoints = (
        endpoint if role == "source" else edge.source,
        endpoint if role == "target" else edge.target,
    )
    choice = controller.choose_dataset_area_relation(
        (e.id for e in endpoints if e.kind.value == "element"), force_prompt=True
    )
    if choice is None:
        return None
    edge_type, properties = relation_for_dataset_choice(
        choice,
        *endpoints,
        edge.edge_type,
        controller.elements_cache,
        edge.properties,
        dataset_bindings=dataset_bindings(controller.main_window_logic),
    )
    if (
        service.revision != revision
        or generation != controller._project_generation
        or controller.edges_map.get(edge_id) is not edge
    ):
        return None
    gateway = controller._project_mutation_gateway()
    if gateway is None:
        return None
    result = gateway.run(
        lambda: service.repoint_edge_endpoint(
            edge_id, role, endpoint, edge_type=edge_type, properties=properties
        ),
        label=QCoreApplication.translate(
            "FrameActions", "Изменить конечную точку связи"
        ),
    )
    if result:
        controller.edges_changed_signal.emit()
        controller.data_manager.trigger_auto_save()
        controller.update_view()
    return result


def complete_repoint(owner, target):
    request = owner.repoint_request
    owner.reset_state()
    if target is None:
        return False
    result = apply_repoint(
        owner.canvas_controller,
        request.edge_id,
        request.role,
        EdgeEndpoint(target.kind, target.id),
        expected_revision=request.revision,
    )
    if not result:
        report_block(
            owner.canvas_controller,
            QCoreApplication.translate(
                "FrameActions",
                "Связь не изменена: проверьте конечные точки и блокировки",
            ),
        )
    return bool(result)


def add_repoint_actions(menu, controller, edge_id):
    for role, title in (
        (
            "source",
            QCoreApplication.translate(
                "FrameActions", "Переместить источник связи на канвасе…"
            ),
        ),
        (
            "target",
            QCoreApplication.translate(
                "FrameActions", "Переместить цель связи на канвасе…"
            ),
        ),
    ):
        action = menu.addAction(title)
        action.setObjectName("frameAction_repoint_" + role)
        action.setEnabled(not controller.is_object_locked("edge", edge_id))
        action.triggered.connect(
            lambda _checked=False, r=role: begin_repoint(controller, edge_id, r)
        )
