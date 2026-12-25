"""Create a dataset intent even before that dataset has Canvas annotations."""

from ui_common import notifications

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QInputDialog

from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_FORMAT,
    DATASET_MODEL_RELATION_FORMAT,
)
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType


def dataset_bindings(main_window):
    """Project dataset choices plus referenced datasets unavailable in Learning."""
    from screen_selector.selector.domain.dataset_relations import logical_binding

    canvas = getattr(main_window, "canvas_controller", None)
    graph = getattr(canvas, "graph_manager", None)
    edges = getattr(graph, "edge_objects", {})
    bindings = {}
    for edge in edges.values():
        for role in ("source", "target"):
            binding = logical_binding(edge, role)
            if binding:
                bindings[binding["dataset_id"]] = binding
    workspace = getattr(main_window, "learning_workspace", None)
    for choice in getattr(workspace, "_dataset_choices", ()) or ():
        bindings[choice.draft_id] = {
            "format": DATASET_BINDING_FORMAT,
            "dataset_id": choice.draft_id,
            "task_ref": choice.task_ref,
            "name": choice.name,
        }
    return bindings


def create_dataset_relation(controller, subject):
    workspace = getattr(controller.main_window_logic, "learning_workspace", None)
    choices = tuple(getattr(workspace, "_dataset_choices", ()) or ())
    if not choices:
        notifications.information(
            controller.view,
            QCoreApplication.translate("CanvasAuthoring", "Связь с датасетом"),
            QCoreApplication.translate(
                "CanvasAuthoring",
                "Сначала создайте датасет. Модель и размеченные изображения пока не требуются.",
            ),
        )
        return False
    labels = [f"{choice.name} · {choice.draft_id[:8]}" for choice in choices]
    label, accepted = QInputDialog.getItem(
        controller.view,
        QCoreApplication.translate("CanvasAuthoring", "Связь с датасетом"),
        QCoreApplication.translate(
            "CanvasAuthoring",
            "Выберите источник будущей основной модели. Связь сохранится после удаления рамок датасета.",
        ),
        labels,
        0,
        False,
    )
    if not accepted:
        return False
    choice = choices[labels.index(label)]
    binding = {
        "format": DATASET_BINDING_FORMAT,
        "dataset_id": choice.draft_id,
        "task_ref": choice.task_ref,
        "name": choice.name,
    }
    properties = {
        "dataset_model": {
            "format": DATASET_MODEL_RELATION_FORMAT,
            "model_selection": "active_for_dataset",
            "endpoints": {"target": binding},
        }
    }
    service = controller._relation_service()
    gateway = controller._project_mutation_gateway()
    if service is None or gateway is None:
        return False

    def apply():
        edge = service.create_edge(
            EdgeEndpoint(subject.kind.value, subject.id),
            EdgeEndpoint.dataset_model(choice.draft_id),
            edge_type=EdgeType.DATASET_MODEL,
            properties=properties,
        )
        if edge is not None:
            controller.edge_controller._notify_edges_changed()
        return edge is not None

    return gateway.run(
        apply,
        label=QCoreApplication.translate(
            "CanvasAuthoring", "Создать связь с датасетом"
        ),
    )
