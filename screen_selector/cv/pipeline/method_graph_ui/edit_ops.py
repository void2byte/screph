from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .catalog import build_graph_node
from .models import GraphEdgeSpec, GraphNodeSpec, GraphSpec, new_graph_edge


_UNIQUE_NODE_TYPES = {
    "source_image",
    "source_point_prompt",
    "result_output",
}


@dataclass
class GraphEditResult:
    ok: bool
    message: str = ""
    node: GraphNodeSpec | None = None
    edge: GraphEdgeSpec | None = None


def _get_node(spec: GraphSpec, node_id: str) -> Optional[GraphNodeSpec]:
    target_id = str(node_id or "").strip()
    for node in (spec.nodes or []):
        if str(getattr(node, "id", "") or "") == target_id:
            return node
    return None


def _get_port(port_specs, port_key: str):
    target_key = str(port_key or "").strip()
    for port in (port_specs or ()):
        if str(getattr(port, "key", "") or "") == target_key:
            return port
    return None


def _has_path(spec: GraphSpec, start_node_id: str, target_node_id: str) -> bool:
    start = str(start_node_id or "").strip()
    target = str(target_node_id or "").strip()
    if not start or not target:
        return False
    adjacency: dict[str, list[str]] = {}
    for edge in (spec.edges or []):
        if not bool(getattr(edge, "enabled", True)):
            continue
        adjacency.setdefault(str(edge.source_node_id or ""), []).append(
            str(edge.target_node_id or "")
        )
    stack = [start]
    visited: set[str] = set()
    while stack:
        node_id = stack.pop()
        if node_id == target:
            return True
        if node_id in visited:
            continue
        visited.add(node_id)
        stack.extend(adjacency.get(node_id, ()))
    return False


def add_graph_node(
    spec: GraphSpec,
    node_type: str,
    *,
    title: str | None = None,
    position: tuple[float, float] = (0.0, 0.0),
) -> GraphEditResult:
    normalized_type = str(node_type or "").strip()
    if not normalized_type:
        return GraphEditResult(False, "Node type is required.")
    if normalized_type in _UNIQUE_NODE_TYPES:
        if any(
            str(getattr(node, "node_type", "") or "") == normalized_type
            for node in (spec.nodes or [])
        ):
            return GraphEditResult(False, f'Node "{normalized_type}" is already present.')
    node = build_graph_node(
        normalized_type,
        title=title,
        position=position,
    )
    spec.nodes.append(node)
    return GraphEditResult(True, "Node added.", node=node)


def remove_graph_node(spec: GraphSpec, node_id: str) -> GraphEditResult:
    target_id = str(node_id or "").strip()
    if not target_id:
        return GraphEditResult(False, "Node id is required.")
    node = _get_node(spec, target_id)
    if node is None:
        return GraphEditResult(False, "Selected node was not found.")
    spec.nodes = [item for item in (spec.nodes or []) if str(item.id or "") != target_id]
    spec.edges = [
        edge
        for edge in (spec.edges or [])
        if str(edge.source_node_id or "") != target_id
        and str(edge.target_node_id or "") != target_id
    ]
    return GraphEditResult(True, "Node removed.", node=node)


def update_graph_node(
    spec: GraphSpec,
    node_id: str,
    *,
    title: str | None = None,
    enabled: bool | None = None,
    params: dict | None = None,
    metadata: dict | None = None,
) -> GraphEditResult:
    target_id = str(node_id or "").strip()
    if not target_id:
        return GraphEditResult(False, "Node id is required.")
    node = _get_node(spec, target_id)
    if node is None:
        return GraphEditResult(False, "Selected node was not found.")
    if title is not None:
        normalized_title = str(title or "").strip()
        node.title = normalized_title or str(node.node_type or node.id or "Node")
    if enabled is not None:
        node.enabled = bool(enabled)
    if params is not None:
        node.params = dict(params or {})
    if metadata is not None:
        node.metadata = dict(metadata or {})
    return GraphEditResult(True, "Node updated.", node=node)


def connect_graph_nodes(
    spec: GraphSpec,
    *,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> GraphEditResult:
    source = _get_node(spec, source_node_id)
    target = _get_node(spec, target_node_id)
    if source is None or target is None:
        return GraphEditResult(False, "Source or target node was not found.")
    if str(source.id or "") == str(target.id or ""):
        return GraphEditResult(False, "Self-links are not supported.")

    source_port = _get_port(source.outputs, source_port_key)
    target_port = _get_port(target.inputs, target_port_key)
    if source_port is None:
        return GraphEditResult(False, "Source output port was not found.")
    if target_port is None:
        return GraphEditResult(False, "Target input port was not found.")
    if str(source_port.kind or "") != str(target_port.kind or ""):
        return GraphEditResult(
            False,
            f'Port kind mismatch: "{source_port.kind}" -> "{target_port.kind}".',
        )
    if any(
        str(edge.source_node_id or "") == str(source.id or "")
        and str(edge.source_port_key or "") == str(source_port.key or "")
        and str(edge.target_node_id or "") == str(target.id or "")
        and str(edge.target_port_key or "") == str(target_port.key or "")
        for edge in (spec.edges or [])
    ):
        return GraphEditResult(False, "These ports are already connected.")
    if not bool(getattr(target_port, "multi_input", False)):
        if any(
            str(edge.target_node_id or "") == str(target.id or "")
            and str(edge.target_port_key or "") == str(target_port.key or "")
            and bool(getattr(edge, "enabled", True))
            for edge in (spec.edges or [])
        ):
            return GraphEditResult(False, "Target input already has an incoming link.")
    if _has_path(spec, str(target.id or ""), str(source.id or "")):
        return GraphEditResult(False, "This link would create a cycle in the method flow.")

    edge = new_graph_edge(
        source_node_id=str(source.id or ""),
        source_port_key=str(source_port.key or ""),
        target_node_id=str(target.id or ""),
        target_port_key=str(target_port.key or ""),
    )
    spec.edges.append(edge)
    return GraphEditResult(True, "Nodes connected.", edge=edge)


def disconnect_graph_edge(spec: GraphSpec, edge_id: str) -> GraphEditResult:
    target_id = str(edge_id or "").strip()
    if not target_id:
        return GraphEditResult(False, "Edge id is required.")
    removed: Optional[GraphEdgeSpec] = None
    kept_edges: list[GraphEdgeSpec] = []
    for edge in (spec.edges or []):
        if removed is None and str(edge.id or "") == target_id:
            removed = edge
            continue
        kept_edges.append(edge)
    if removed is None:
        return GraphEditResult(False, "Selected connection was not found.")
    spec.edges = kept_edges
    return GraphEditResult(True, "Connection removed.", edge=removed)


def reconnect_graph_edge(
    spec: GraphSpec,
    edge_id: str,
    *,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> GraphEditResult:
    target_id = str(edge_id or "").strip()
    if not target_id:
        return GraphEditResult(False, "Edge id is required.")
    existing = next(
        (
            edge
            for edge in (spec.edges or [])
            if str(getattr(edge, "id", "") or "") == target_id
        ),
        None,
    )
    if existing is None:
        return GraphEditResult(False, "Selected connection was not found.")
    if (
        str(existing.source_node_id or "") == str(source_node_id or "").strip()
        and str(existing.source_port_key or "") == str(source_port_key or "").strip()
        and str(existing.target_node_id or "") == str(target_node_id or "").strip()
        and str(existing.target_port_key or "") == str(target_port_key or "").strip()
    ):
        return GraphEditResult(True, "Connection unchanged.", edge=existing)

    disconnect_result = disconnect_graph_edge(spec, target_id)
    if not disconnect_result.ok:
        return disconnect_result

    connect_result = connect_graph_nodes(
        spec,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if connect_result.ok:
        return GraphEditResult(True, "Connection rewired.", edge=connect_result.edge)

    if disconnect_result.edge is not None:
        spec.edges.append(disconnect_result.edge)
    return GraphEditResult(False, connect_result.message or "Could not rewire connection.", edge=disconnect_result.edge)
