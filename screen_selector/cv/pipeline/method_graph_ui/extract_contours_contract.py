from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from .models import GraphNodeSpec, GraphSpec, graph_node_is_active_for_spec


EXTRACT_CONTOURS_NODE_TYPE = "extract_contours"
EXTRACT_CONTOURS_MASK_MODE = "mask"
EXTRACT_CONTOURS_IMAGE_MODE = "image"
EXTRACT_CONTOURS_CONFLICT_MODE = "conflict"
EXTRACT_CONTOURS_DISCONNECTED_MODE = "disconnected"
EXTRACT_CONTOURS_INPUT_PORTS = frozenset(
    {EXTRACT_CONTOURS_MASK_MODE, EXTRACT_CONTOURS_IMAGE_MODE}
)


def is_extract_contours_node(node: GraphNodeSpec | None) -> bool:
    return (
        node is not None
        and str(getattr(node, "node_type", "") or "").strip()
        == EXTRACT_CONTOURS_NODE_TYPE
    )


def extract_contours_input_mode(spec: GraphSpec, node_id: str) -> str:
    """Return the mode selected by the node's enabled incoming connection."""
    target_id = str(node_id or "").strip()
    active_nodes = {node.id for node in spec.nodes if graph_node_is_active_for_spec(spec, node)}
    connected_ports = {
        str(getattr(edge, "target_port_key", "") or "").strip()
        for edge in tuple(getattr(spec, "edges", ()) or ())
        if edge.enabled and edge.source_node_id in active_nodes
        and str(getattr(edge, "target_node_id", "") or "").strip()
        == target_id
        and str(getattr(edge, "target_port_key", "") or "").strip()
        in EXTRACT_CONTOURS_INPUT_PORTS
    }
    if connected_ports == {EXTRACT_CONTOURS_IMAGE_MODE}:
        return EXTRACT_CONTOURS_IMAGE_MODE
    if connected_ports == {EXTRACT_CONTOURS_MASK_MODE}:
        return EXTRACT_CONTOURS_MASK_MODE
    if connected_ports:
        return EXTRACT_CONTOURS_CONFLICT_MODE
    return EXTRACT_CONTOURS_DISCONNECTED_MODE


def extract_contours_mode_subtitle(mode: str) -> str:
    labels = {
        EXTRACT_CONTOURS_IMAGE_MODE: QT_TRANSLATE_NOOP(
            "CVMethodGraphView",
            "РАСШИРЕННЫЙ: image → contours",
        ),
        EXTRACT_CONTOURS_MASK_MODE: QT_TRANSLATE_NOOP(
            "CVMethodGraphView",
            "СТАНДАРТНЫЙ: mask → contours",
        ),
        EXTRACT_CONTOURS_CONFLICT_MODE: QT_TRANSLATE_NOOP(
            "CVMethodGraphView",
            "КОНФЛИКТ: подключены mask и image",
        ),
        EXTRACT_CONTOURS_DISCONNECTED_MODE: QT_TRANSLATE_NOOP(
            "CVMethodGraphView",
            "РЕЖИМ: подключите mask или image",
        ),
    }
    return QCoreApplication.translate(
        "CVMethodGraphView",
        labels.get(mode, labels[EXTRACT_CONTOURS_DISCONNECTED_MODE]),
    )


def activate_extract_contours_input(
    spec: GraphSpec,
    node: GraphNodeSpec,
    target_port_key: str,
) -> tuple[str, ...]:
    """Make mask/image inputs mutually exclusive before adding a new edge."""
    active_port = str(target_port_key or "").strip()
    if not is_extract_contours_node(node) or active_port not in EXTRACT_CONTOURS_INPUT_PORTS:
        return ()

    inactive_port = (
        EXTRACT_CONTOURS_MASK_MODE
        if active_port == EXTRACT_CONTOURS_IMAGE_MODE
        else EXTRACT_CONTOURS_IMAGE_MODE
    )
    removed_ids: list[str] = []
    kept_edges = []
    for edge in tuple(getattr(spec, "edges", ()) or ()):
        is_inactive_input = (
            str(getattr(edge, "target_node_id", "") or "").strip()
            == str(getattr(node, "id", "") or "").strip()
            and str(getattr(edge, "target_port_key", "") or "").strip()
            == inactive_port
        )
        if is_inactive_input:
            removed_ids.append(str(getattr(edge, "id", "") or ""))
        else:
            kept_edges.append(edge)
    spec.edges = kept_edges
    return tuple(item for item in removed_ids if item)
