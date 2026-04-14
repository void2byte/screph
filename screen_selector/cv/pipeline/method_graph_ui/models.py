from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple
import uuid

logger = logging.getLogger(__name__)


GRAPH_NODE_LAYOUT_METADATA_KEY = "layout"
GRAPH_NODE_LAYOUT_SIZE_KEY = "size"


class GraphNodeRole(str, Enum):
    SOURCE = "source"
    METHOD = "method"
    CONTROL = "control"
    UTILITY = "utility"
    SINK = "sink"


@dataclass(frozen=True)
class GraphPortSpec:
    key: str
    kind: str
    label: str = ""
    optional: bool = False
    multi_input: bool = False
    description: str = ""


@dataclass
class GraphNodeSpec:
    id: str
    node_type: str
    title: str
    role: GraphNodeRole | str = GraphNodeRole.METHOD
    enabled: bool = True
    params: Dict[str, Any] = field(default_factory=dict)
    inputs: Tuple[GraphPortSpec, ...] = ()
    outputs: Tuple[GraphPortSpec, ...] = ()
    position: Tuple[float, float] = (0.0, 0.0)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphEdgeSpec:
    id: str
    source_node_id: str
    source_port_key: str
    target_node_id: str
    target_port_key: str
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphSpec:
    version: int = 1
    nodes: List[GraphNodeSpec] = field(default_factory=list)
    edges: List[GraphEdgeSpec] = field(default_factory=list)
    auto_apply_auto_tune: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)


def _normalize_kind(kind: Any) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def new_graph_node(
    node_type: str,
    title: str,
    *,
    role: GraphNodeRole | str = GraphNodeRole.METHOD,
    enabled: bool = True,
    params: Optional[Dict[str, Any]] = None,
    inputs: Iterable[GraphPortSpec] = (),
    outputs: Iterable[GraphPortSpec] = (),
    position: Tuple[float, float] = (0.0, 0.0),
    metadata: Optional[Dict[str, Any]] = None,
    node_id: Optional[str] = None,
) -> GraphNodeSpec:
    return GraphNodeSpec(
        id=str(node_id or uuid.uuid4()),
        node_type=str(node_type or "").strip(),
        title=str(title or node_type or "").strip(),
        role=role,
        enabled=bool(enabled),
        params=dict(params or {}),
        inputs=tuple(inputs or ()),
        outputs=tuple(outputs or ()),
        position=(float(position[0]), float(position[1])),
        metadata=dict(metadata or {}),
    )


def new_graph_edge(
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
    *,
    enabled: bool = True,
    metadata: Optional[Dict[str, Any]] = None,
    edge_id: Optional[str] = None,
) -> GraphEdgeSpec:
    return GraphEdgeSpec(
        id=str(edge_id or uuid.uuid4()),
        source_node_id=str(source_node_id or "").strip(),
        source_port_key=str(source_port_key or "").strip(),
        target_node_id=str(target_node_id or "").strip(),
        target_port_key=str(target_port_key or "").strip(),
        enabled=bool(enabled),
        metadata=dict(metadata or {}),
    )


def get_graph_node_layout_size(node: GraphNodeSpec) -> tuple[float, float] | None:
    metadata = dict(getattr(node, "metadata", {}) or {})
    layout = metadata.get(GRAPH_NODE_LAYOUT_METADATA_KEY)
    if not isinstance(layout, dict):
        return None
    raw_size = layout.get(GRAPH_NODE_LAYOUT_SIZE_KEY)
    if not isinstance(raw_size, (list, tuple)) or len(raw_size) < 2:
        return None
    try:
        width = max(float(raw_size[0]), 1.0)
        height = max(float(raw_size[1]), 1.0)
    except Exception as exc:
        logger.debug("Method-flow models: failed to read node layout size node_id=%s", str(getattr(node, "id", "") or ""), exc_info=exc)
        return None
    return width, height


def set_graph_node_layout_size(node: GraphNodeSpec, size: tuple[float, float] | None) -> None:
    metadata = dict(getattr(node, "metadata", {}) or {})
    layout = dict(metadata.get(GRAPH_NODE_LAYOUT_METADATA_KEY) or {})
    if size is None:
        layout.pop(GRAPH_NODE_LAYOUT_SIZE_KEY, None)
    else:
        try:
            width = max(float(size[0]), 1.0)
            height = max(float(size[1]), 1.0)
        except Exception as exc:
            logger.debug("Method-flow models: failed to set node layout size node_id=%s", str(getattr(node, "id", "") or ""), exc_info=exc)
            return
        layout[GRAPH_NODE_LAYOUT_SIZE_KEY] = [width, height]
    if layout:
        metadata[GRAPH_NODE_LAYOUT_METADATA_KEY] = layout
    else:
        metadata.pop(GRAPH_NODE_LAYOUT_METADATA_KEY, None)
    node.metadata = metadata


def serialize_graph_port(port: GraphPortSpec) -> Dict[str, Any]:
    return {
        "key": str(port.key or "").strip(),
        "kind": _normalize_kind(port.kind),
        "label": str(port.label or ""),
        "optional": bool(port.optional),
        "multi_input": bool(port.multi_input),
        "description": str(port.description or ""),
    }


def deserialize_graph_port(data: Any) -> Optional[GraphPortSpec]:
    if not isinstance(data, dict):
        return None
    key = str(data.get("key") or "").strip()
    kind = _normalize_kind(data.get("kind"))
    if not key or not kind:
        return None
    return GraphPortSpec(
        key=key,
        kind=kind,
        label=str(data.get("label") or ""),
        optional=bool(data.get("optional", False)),
        multi_input=bool(data.get("multi_input", False)),
        description=str(data.get("description") or ""),
    )


def serialize_graph_node(node: GraphNodeSpec) -> Dict[str, Any]:
    return {
        "id": str(node.id or ""),
        "node_type": str(node.node_type or ""),
        "title": str(node.title or ""),
        "role": str(getattr(node.role, "value", node.role) or ""),
        "enabled": bool(node.enabled),
        "params": dict(node.params or {}),
        "inputs": [serialize_graph_port(port) for port in (node.inputs or ())],
        "outputs": [serialize_graph_port(port) for port in (node.outputs or ())],
        "position": [float(node.position[0]), float(node.position[1])],
        "metadata": dict(node.metadata or {}),
    }


def deserialize_graph_node(data: Any) -> Optional[GraphNodeSpec]:
    if not isinstance(data, dict):
        return None
    node_type = str(data.get("node_type") or "").strip()
    if not node_type:
        return None
    role_raw = str(data.get("role") or GraphNodeRole.METHOD.value).strip()
    try:
        role: GraphNodeRole | str = GraphNodeRole(role_raw)
    except Exception as exc:
        logger.debug("Method-flow models: unknown node role %s; keeping raw value", role_raw, exc_info=exc)
        role = role_raw or GraphNodeRole.METHOD
    raw_position = data.get("position", [0.0, 0.0])
    x = 0.0
    y = 0.0
    if isinstance(raw_position, (list, tuple)) and len(raw_position) >= 2:
        try:
            x = float(raw_position[0])
            y = float(raw_position[1])
        except Exception as exc:
            logger.debug("Method-flow models: failed to normalize node position node_type=%s", node_type, exc_info=exc)
            x = 0.0
            y = 0.0
    ports_in = tuple(
        port
        for port in (deserialize_graph_port(item) for item in (data.get("inputs") or []))
        if port is not None
    )
    ports_out = tuple(
        port
        for port in (deserialize_graph_port(item) for item in (data.get("outputs") or []))
        if port is not None
    )
    return GraphNodeSpec(
        id=str(data.get("id") or uuid.uuid4()),
        node_type=node_type,
        title=str(data.get("title") or node_type),
        role=role,
        enabled=bool(data.get("enabled", True)),
        params=dict(data.get("params", {}) or {}),
        inputs=ports_in,
        outputs=ports_out,
        position=(x, y),
        metadata=dict(data.get("metadata", {}) or {}),
    )


def serialize_graph_edge(edge: GraphEdgeSpec) -> Dict[str, Any]:
    return {
        "id": str(edge.id or ""),
        "source_node_id": str(edge.source_node_id or ""),
        "source_port_key": str(edge.source_port_key or ""),
        "target_node_id": str(edge.target_node_id or ""),
        "target_port_key": str(edge.target_port_key or ""),
        "enabled": bool(edge.enabled),
        "metadata": dict(edge.metadata or {}),
    }


def deserialize_graph_edge(data: Any) -> Optional[GraphEdgeSpec]:
    if not isinstance(data, dict):
        return None
    source_node_id = str(data.get("source_node_id") or "").strip()
    target_node_id = str(data.get("target_node_id") or "").strip()
    source_port_key = str(data.get("source_port_key") or "").strip()
    target_port_key = str(data.get("target_port_key") or "").strip()
    if not source_node_id or not target_node_id or not source_port_key or not target_port_key:
        return None
    return GraphEdgeSpec(
        id=str(data.get("id") or uuid.uuid4()),
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
        enabled=bool(data.get("enabled", True)),
        metadata=dict(data.get("metadata", {}) or {}),
    )


def serialize_graph_spec(spec: GraphSpec) -> Dict[str, Any]:
    return {
        "version": int(getattr(spec, "version", 1) or 1),
        "auto_apply_auto_tune": bool(getattr(spec, "auto_apply_auto_tune", False)),
        "nodes": [serialize_graph_node(node) for node in (spec.nodes or [])],
        "edges": [serialize_graph_edge(edge) for edge in (spec.edges or [])],
        "metadata": dict(getattr(spec, "metadata", {}) or {}),
    }


def deserialize_graph_spec(data: Any) -> GraphSpec:
    if not isinstance(data, dict):
        return GraphSpec()
    try:
        version = int(data.get("version", 1) or 1)
    except Exception as exc:
        logger.debug("Method-flow models: failed to normalize graph spec version", exc_info=exc)
        version = 1
    nodes = [
        node
        for node in (deserialize_graph_node(item) for item in (data.get("nodes") or []))
        if node is not None
    ]
    edges = [
        edge
        for edge in (deserialize_graph_edge(item) for item in (data.get("edges") or []))
        if edge is not None
    ]
    return GraphSpec(
        version=version,
        nodes=nodes,
        edges=edges,
        auto_apply_auto_tune=bool(data.get("auto_apply_auto_tune", False)),
        metadata=dict(data.get("metadata", {}) or {}),
    )
