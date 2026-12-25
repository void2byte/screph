"""Presentation of logical dataset links in the ordinary tree and graph."""

from PySide6.QtCore import QCoreApplication
from ui_common.icons import themed_icon

from screen_selector.selector.project_io.project_graph import (
    ProjectGraph,
    ProjectGraphEdge,
    ProjectGraphNode,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.ui.relation_type_presenter import relation_type_label
from ui_common.dataset_colors import dataset_color


def dataset_label(reference):
    name = reference.name or QCoreApplication.translate(
        "DatasetReferences", "ожидает импорта"
    )
    return QCoreApplication.translate("DatasetReferences", "Датасет: {name}").format(
        name=name
    )


def connection_label(connection):
    if connection.edge_type == "dataset_model":
        return QCoreApplication.translate(
            "DatasetReferences", "будущая основная модель"
        )
    label = QCoreApplication.translate(
        "DatasetReferences", "изображение · {relation}"
    ).format(
        relation=relation_type_label(EdgeType(connection.edge_type)),
    )
    return f"{label} · #{connection.area_id}"


def dataset_icon(dataset_id):
    return themed_icon("dataset", backing=dataset_color(dataset_id).name(), max_size=12)


def with_dataset_references(graph, datasets, connections):
    keys = dict.fromkeys(connection.dataset_key for connection in connections)
    subject_depths = {node.node_id: node.depth for node in graph.nodes}
    nodes = tuple(
        ProjectGraphNode(
            node_id=datasets[key].node_id,
            label=dataset_label(datasets[key]),
            kind="dataset",
            status="ready",
            detail=QCoreApplication.translate(
                "DatasetReferences", "Открыть датасет и его области"
            ),
            tags=(
                f"dataset_color={dataset_color(datasets[key].dataset_id or key).name()}",
            ),
            depth=min(
                subject_depths[c.subject_id]
                for c in connections
                if c.dataset_key == key
            )
            + 1,
        )
        for key in keys
    )
    edges = tuple(
        ProjectGraphEdge(
            source=connection.source,
            target=connection.target,
            kind=connection.edge_type,
            edge_id=connection.edge_id,
        )
        for connection in connections
    )
    return ProjectGraph(nodes=graph.nodes + nodes, edges=graph.edges + edges)
