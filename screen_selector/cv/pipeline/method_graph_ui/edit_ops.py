from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .catalog import build_graph_node, get_graph_node_descriptor, graph_spec_cv_mode
from .models import (
    UNIQUE_NODE_TYPES,
    GraphEdgeSpec,
    GraphNodeSpec,
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
    resolve_graph_output_binding,
)
from .extract_contours_contract import activate_extract_contours_input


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
    if normalized_type in UNIQUE_NODE_TYPES:
        if any(
            str(getattr(node, "node_type", "") or "") == normalized_type
            for node in (spec.nodes or [])
        ):
            return GraphEditResult(False, f'Node "{normalized_type}" is already present.')
    node = build_graph_node(
        normalized_type,
        title=title,
        position=position,
        cv_mode=graph_spec_cv_mode(spec),
    )
    binding = resolve_graph_output_binding(spec)
    spec.nodes.append(node)
    if normalized_type == "result_output" and not binding.result_node_id:
        spec.output_binding = GraphOutputBinding(
            result_node_id=str(node.id or ""),
            preview_node_id=binding.preview_node_id,
        )
    elif normalized_type == "preview_output" and not binding.preview_node_id:
        spec.output_binding = GraphOutputBinding(
            result_node_id=binding.result_node_id,
            preview_node_id=str(node.id or ""),
        )
    return GraphEditResult(True, "Node added.", node=node)


def remove_graph_node(spec: GraphSpec, node_id: str) -> GraphEditResult:
    target_id = str(node_id or "").strip()
    if not target_id:
        return GraphEditResult(False, "Node id is required.")
    node = _get_node(spec, target_id)
    if node is None:
        return GraphEditResult(False, "Selected node was not found.")
    binding = resolve_graph_output_binding(spec)
    spec.nodes = [item for item in (spec.nodes or []) if str(item.id or "") != target_id]
    spec.edges = [
        edge
        for edge in (spec.edges or [])
        if str(edge.source_node_id or "") != target_id
        and str(edge.target_node_id or "") != target_id
    ]
    spec.output_binding = GraphOutputBinding(
        result_node_id=(
            ""
            if binding.result_node_id == target_id
            else binding.result_node_id
        ),
        preview_node_id=(
            ""
            if binding.preview_node_id == target_id
            else binding.preview_node_id
        ),
    )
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
    if params is not None:
        try:
            descriptor = get_graph_node_descriptor(node.node_type, cv_mode=graph_spec_cv_mode(spec), params=params)
        except (ValueError, TypeError) as exc:
            return GraphEditResult(False, str(exc))
        if descriptor is not None:
            node.inputs = descriptor.inputs
            node.outputs = descriptor.outputs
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


def unavailable_graph_inputs(
    spec: GraphSpec, source_node_id: str, source_port_key: str,
) -> dict[tuple[str, str], str]:
    """Explain which input slots cannot accept a new wire from this output."""
    repeated = {(node.id, port.key) for node in spec.nodes for port in node.inputs if port.multi_input}
    reasons = {}
    for edge in spec.edges:
        slot = (edge.target_node_id, edge.target_port_key)
        if edge.source_node_id == source_node_id and edge.source_port_key == source_port_key:
            reasons[slot] = "These ports are already connected."
        elif edge.enabled and slot not in repeated:
            reasons.setdefault(slot, "Target input already has an incoming link.")
    return reasons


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
    conflict = unavailable_graph_inputs(spec, source.id, source_port.key).get((target.id, target_port.key))
    if conflict:
        return GraphEditResult(False, conflict)
    if _has_path(spec, str(target.id or ""), str(source.id or "")):
        return GraphEditResult(False, "This link would create a cycle in the processing graph.")

    replaced_edge_ids = activate_extract_contours_input(
        spec,
        target,
        str(target_port.key or ""),
    )
    edge = new_graph_edge(
        source_node_id=str(source.id or ""),
        source_port_key=str(source_port.key or ""),
        target_node_id=str(target.id or ""),
        target_port_key=str(target_port.key or ""),
    )
    spec.edges.append(edge)
    message = (
        "Nodes connected; the previous contours input was replaced."
        if replaced_edge_ids
        else "Nodes connected."
    )
    return GraphEditResult(True, message, edge=edge)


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
