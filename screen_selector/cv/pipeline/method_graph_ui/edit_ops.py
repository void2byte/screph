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
from .execution_scope import active_graph_edges


DUPLICATE_CONNECTION = "These ports are already connected."
OCCUPIED_INPUT = "Target input already has an incoming link."
CONNECTION_CYCLE = "This link would create a cycle in the processing graph."


@dataclass
class GraphEditResult:
    ok: bool
    message: str = ""
    node: GraphNodeSpec | None = None
    edge: GraphEdgeSpec | None = None


def ordered_input_edges(spec: GraphSpec, node_id: str, port_key: str) -> list[GraphEdgeSpec]:
    return sorted(
        (edge for edge in spec.edges
         if edge.target_node_id == node_id and edge.target_port_key == port_key),
        key=lambda edge: edge.input_order,
    )


def _renumber(edges: list[GraphEdgeSpec]) -> None:
    for index, edge in enumerate(edges):
        edge.input_order = index


def move_graph_edge(spec: GraphSpec, edge_id: str, input_order: int) -> GraphEditResult:
    edge = next((item for item in spec.edges if item.id == edge_id), None)
    if edge is None:
        return GraphEditResult(False, "Selected connection was not found.")
    target = _get_node(spec, edge.target_node_id)
    port = _get_port(target.inputs, edge.target_port_key) if target else None
    if not port or not port.multi_input:
        return GraphEditResult(False, "Only a multi-input port supports reordering.")
    group = ordered_input_edges(spec, edge.target_node_id, edge.target_port_key)
    if type(input_order) is not int or not 0 <= input_order < len(group):
        return GraphEditResult(False, f"input_order must be between 0 and {len(group) - 1}.")
    group.remove(edge)
    group.insert(input_order, edge)
    _renumber(group)
    return GraphEditResult(True, "Connection moved.", edge=edge)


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
    for edge in active_graph_edges(spec):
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
    affected = {(edge.target_node_id, edge.target_port_key) for edge in spec.edges
                if edge.source_node_id == target_id}
    spec.nodes = [item for item in (spec.nodes or []) if str(item.id or "") != target_id]
    spec.edges = [
        edge
        for edge in (spec.edges or [])
        if str(edge.source_node_id or "") != target_id
        and str(edge.target_node_id or "") != target_id
    ]
    for slot in affected:
        _renumber(ordered_input_edges(spec, *slot))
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
    *, check_capacity: bool = True,
) -> dict[tuple[str, str], str]:
    """Explain which input slots cannot accept a new wire from this output."""
    repeated = {(node.id, port.key) for node in spec.nodes for port in node.inputs if port.multi_input}
    reasons = {}
    active = {edge.id for edge in active_graph_edges(spec)} if check_capacity else set()
    for edge in spec.edges:
        slot = (edge.target_node_id, edge.target_port_key)
        if edge.source_node_id == source_node_id and edge.source_port_key == source_port_key:
            reasons[slot] = DUPLICATE_CONNECTION
        elif edge.id in active and slot not in repeated:
            reasons.setdefault(slot, OCCUPIED_INPUT)
    return reasons


def connect_graph_nodes(
    spec: GraphSpec,
    *,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
    input_order: int | None = None,
    enabled: bool = True,
    switch_input: bool = True,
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
    active = enabled and source.enabled and target.enabled
    conflict = unavailable_graph_inputs(
        spec, source.id, source_port.key, check_capacity=active,
    ).get((target.id, target_port.key))
    if conflict:
        return GraphEditResult(False, conflict)
    if active and _has_path(spec, str(target.id or ""), str(source.id or "")):
        return GraphEditResult(False, CONNECTION_CYCLE)

    group = ordered_input_edges(spec, target.id, target_port.key)
    if input_order is None:
        input_order = len(group)
    elif type(input_order) is not int or not 0 <= input_order <= len(group):
        return GraphEditResult(False, f"input_order must be between 0 and {len(group)}.")
    replaced_edge_ids = ()
    if switch_input and enabled:
        replaced_edge_ids = activate_extract_contours_input(spec, target, target_port.key)
    edge = new_graph_edge(
        enabled=enabled,
        source_node_id=str(source.id or ""),
        source_port_key=str(source_port.key or ""),
        target_node_id=str(target.id or ""),
        target_port_key=str(target_port.key or ""),
    )
    group.insert(input_order, edge)
    _renumber(group)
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
    _renumber(ordered_input_edges(spec, removed.target_node_id, removed.target_port_key))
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

    original = spec.edges
    spec.edges = [edge for edge in original if edge is not existing]
    previous_slot = existing.target_node_id, existing.target_port_key
    same_input = previous_slot == (str(target_node_id or "").strip(), str(target_port_key or "").strip())
    position = None
    if same_input:
        position = sum(edge.input_order < existing.input_order for edge in ordered_input_edges(spec, *previous_slot))
    connect_result = connect_graph_nodes(
        spec,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
        input_order=position,
        enabled=existing.enabled,
        switch_input=not same_input,
    )
    if connect_result.ok and connect_result.edge is not None:
        connect_result.edge.id = existing.id
        connect_result.edge.metadata = existing.metadata
        if not same_input:
            _renumber(ordered_input_edges(spec, *previous_slot))
        return GraphEditResult(True, "Connection rewired.", edge=connect_result.edge)
    spec.edges = original
    return GraphEditResult(False, connect_result.message or "Could not rewire connection.", edge=existing)
