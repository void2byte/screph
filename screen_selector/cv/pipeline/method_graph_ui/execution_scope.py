"""Dependencies of the explicitly selected graph outputs."""

from __future__ import annotations

from collections.abc import Iterable

from .models import GraphEdgeSpec, GraphSpec, graph_node_is_active_for_spec


def active_graph_edges(spec: GraphSpec) -> list[GraphEdgeSpec]:
    """Keep broken endpoints for diagnostics, skip explicitly dormant connections."""
    inactive_ids = {node.id for node in spec.nodes if not graph_node_is_active_for_spec(spec, node)}
    unary_nodes = {
        node.id for node in spec.nodes
        if node.node_type == "logic_boolean" and node.params.get("operator") == "not"
    }
    return [
        edge for edge in spec.edges
        if edge.enabled
        and edge.source_node_id not in inactive_ids
        and edge.target_node_id not in inactive_ids
        and not (edge.target_node_id in unary_nodes and edge.target_port_key == "b")
    ]


def collect_dependency_ids(roots: Iterable[str], edges: Iterable[object]) -> set[str]:
    incoming: dict[str, set[str]] = {}
    for edge in edges:
        if bool(getattr(edge, "enabled", True)):
            incoming.setdefault(str(edge.target_node_id), set()).add(str(edge.source_node_id))
    required: set[str] = set()
    pending = [str(root) for root in roots if root]
    while pending:
        node_id = pending.pop()
        if node_id in required:
            continue
        required.add(node_id)
        pending.extend(incoming.get(node_id, ()))
    return required
