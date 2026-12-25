from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
import json
import logging
import uuid

from .catalog import build_graph_node, graph_spec_cv_mode
from .comment_frames import (
    CommentFrameSpec,
    deserialize_comment_frame,
    serialize_comment_frame,
)
from .edit_ops import connect_graph_nodes
from .models import (
    GraphEdgeSpec,
    GraphNodeSpec,
    GraphSpec,
    deserialize_graph_edge,
    deserialize_graph_node,
    serialize_graph_edge,
    serialize_graph_node,
)

logger = logging.getLogger(__name__)


METHOD_FLOW_CLIPBOARD_KIND = "screph.method_flow.clipboard"
METHOD_FLOW_CLIPBOARD_VERSION = 1
METHOD_FLOW_CLIPBOARD_SCHEMA_VERSION = "0.1.0"
DEFAULT_PASTE_OFFSET = (48.0, 48.0)
_UNIQUE_NODE_TYPES = {
    "source_image",
    "source_point_prompt",
    "source_frame_stream",
    "result_output",
}


@dataclass
class MethodFlowClipboardPackage:
    nodes: List[GraphNodeSpec] = field(default_factory=list)
    edges: List[GraphEdgeSpec] = field(default_factory=list)
    frames: List[CommentFrameSpec] = field(default_factory=list)
    anchor: Tuple[float, float] = (0.0, 0.0)


@dataclass
class MethodFlowPasteResult:
    ok: bool
    message: str = ""
    nodes: List[GraphNodeSpec] = field(default_factory=list)
    edges: List[GraphEdgeSpec] = field(default_factory=list)
    frames: List[CommentFrameSpec] = field(default_factory=list)


def _normalize_ids(values: Iterable[str]) -> set[str]:
    return {
        str(value or "").strip()
        for value in (values or ())
        if str(value or "").strip()
    }


def _package_anchor(nodes: list[GraphNodeSpec], frames: list[CommentFrameSpec]) -> tuple[float, float]:
    positions: list[tuple[float, float]] = []
    positions.extend((float(node.position[0]), float(node.position[1])) for node in (nodes or []))
    positions.extend((float(frame.position[0]), float(frame.position[1])) for frame in (frames or []))
    if not positions:
        return 0.0, 0.0
    min_x = min(item[0] for item in positions)
    min_y = min(item[1] for item in positions)
    return min_x, min_y


def build_selection_clipboard_package(
    spec: GraphSpec,
    *,
    node_ids: Iterable[str] = (),
    frame_ids: Iterable[str] = (),
) -> MethodFlowClipboardPackage | None:
    selected_node_ids = _normalize_ids(node_ids)
    selected_frame_ids = _normalize_ids(frame_ids)
    nodes = [
        deserialize_graph_node(serialize_graph_node(node))
        for node in (spec.nodes or [])
        if str(node.id or "") in selected_node_ids
    ]
    nodes = [node for node in nodes if node is not None]
    edges = [
        deserialize_graph_edge(serialize_graph_edge(edge))
        for edge in (spec.edges or [])
        if str(edge.source_node_id or "") in selected_node_ids
        and str(edge.target_node_id or "") in selected_node_ids
    ]
    edges = [edge for edge in edges if edge is not None]
    raw_frames = list((getattr(spec, "metadata", {}) or {}).get("comment_frames", []) or [])
    frames = [
        deserialize_comment_frame(item)
        for item in raw_frames
        if isinstance(item, dict) and str(item.get("id") or "") in selected_frame_ids
    ]
    frames = [frame for frame in frames if frame is not None]
    if not nodes and not frames:
        return None
    return MethodFlowClipboardPackage(
        nodes=nodes,
        edges=edges,
        frames=frames,
        anchor=_package_anchor(nodes, frames),
    )


def serialize_clipboard_package(package: MethodFlowClipboardPackage | None) -> dict[str, Any]:
    package = package or MethodFlowClipboardPackage()
    return {
        "json_role": "cv_method_flow_clipboard",
        "kind": METHOD_FLOW_CLIPBOARD_KIND,
        "version": METHOD_FLOW_CLIPBOARD_VERSION,
        "schema_version_semver": METHOD_FLOW_CLIPBOARD_SCHEMA_VERSION,
        "producer": "Screph",
        "anchor": [float(package.anchor[0]), float(package.anchor[1])],
        "nodes": [serialize_graph_node(node) for node in (package.nodes or [])],
        "edges": [serialize_graph_edge(edge) for edge in (package.edges or [])],
        "frames": [serialize_comment_frame(frame) for frame in (package.frames or [])],
    }


def package_to_clipboard_text(package: MethodFlowClipboardPackage | None) -> str:
    return json.dumps(serialize_clipboard_package(package), ensure_ascii=True)


def deserialize_clipboard_package(data: Any) -> MethodFlowClipboardPackage | None:
    if not isinstance(data, dict):
        return None
    if str(data.get("kind") or "").strip() != METHOD_FLOW_CLIPBOARD_KIND:
        return None
    raw_anchor = data.get("anchor", [0.0, 0.0])
    anchor = (0.0, 0.0)
    if isinstance(raw_anchor, (list, tuple)) and len(raw_anchor) >= 2:
        try:
            anchor = (float(raw_anchor[0]), float(raw_anchor[1]))
        except Exception as exc:
            logger.debug("Method-flow clipboard: failed to normalize clipboard anchor", exc_info=exc)
            anchor = (0.0, 0.0)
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
    frames = [
        frame
        for frame in (deserialize_comment_frame(item) for item in (data.get("frames") or []))
        if frame is not None
    ]
    return MethodFlowClipboardPackage(
        nodes=nodes,
        edges=edges,
        frames=frames,
        anchor=anchor,
    )


def clipboard_text_to_package(text: str) -> MethodFlowClipboardPackage | None:
    try:
        payload = json.loads(str(text or "").strip())
    except Exception as exc:
        logger.debug("Method-flow clipboard: failed to deserialize clipboard text", exc_info=exc)
        return None
    return deserialize_clipboard_package(payload)


def paste_clipboard_package(
    spec: GraphSpec,
    package: MethodFlowClipboardPackage | None,
    *,
    target_anchor: tuple[float, float] | None = None,
    offset: tuple[float, float] = DEFAULT_PASTE_OFFSET,
) -> MethodFlowPasteResult:
    package = package or MethodFlowClipboardPackage()
    if not package.nodes and not package.frames:
        return MethodFlowPasteResult(False, "Clipboard does not contain any nodes or groups/comments.")

    if target_anchor is not None:
        delta_x = float(target_anchor[0]) - float(package.anchor[0])
        delta_y = float(target_anchor[1]) - float(package.anchor[1])
    else:
        delta_x = float(offset[0])
        delta_y = float(offset[1])

    node_id_map: dict[str, str] = {}
    pasted_nodes: list[GraphNodeSpec] = []
    pasted_edges: list[GraphEdgeSpec] = []
    pasted_frames: list[CommentFrameSpec] = []
    nodes_before = len(spec.nodes or [])
    edges_before = len(spec.edges or [])

    package_unique_counts: dict[str, int] = {}
    for source_node in (package.nodes or []):
        node_type = str(source_node.node_type or "").strip()
        if node_type in _UNIQUE_NODE_TYPES:
            package_unique_counts[node_type] = package_unique_counts.get(node_type, 0) + 1
    duplicated_package_types = sorted(
        node_type
        for node_type, count in package_unique_counts.items()
        if count > 1
    )
    if duplicated_package_types:
        return MethodFlowPasteResult(
            False,
            "Clipboard contains duplicate unique graph nodes: "
            + ", ".join(duplicated_package_types),
        )

    existing_unique_nodes: dict[str, GraphNodeSpec] = {}
    for node_type in _UNIQUE_NODE_TYPES:
        matches = [
            node
            for node in (spec.nodes or [])
            if str(getattr(node, "node_type", "") or "").strip() == node_type
            and bool(getattr(node, "enabled", True))
        ]
        if len(matches) > 1:
            return MethodFlowPasteResult(
                False,
                f'Graph already contains {len(matches)} enabled "{node_type}" nodes; repair it before pasting.',
            )
        if matches:
            existing_unique_nodes[node_type] = matches[0]

    for source_node in (package.nodes or []):
        source_node_type = str(source_node.node_type or "").strip()
        existing_unique = existing_unique_nodes.get(source_node_type)
        if existing_unique is not None:
            node_id_map[str(source_node.id or "")] = str(existing_unique.id or "")
            continue
        params = dict(getattr(source_node, "params", {}) or {})
        if source_node_type in {"graph_subgraph", "roi_map", "graph_repeat"} and params.get("binding") == "copy":
            from .composition_contracts import copy_definition
            params["definition"] = copy_definition(params.get("definition"))
        pasted_node = build_graph_node(
            source_node_type,
            title=str(source_node.title or source_node.node_type or "Node"),
            enabled=bool(getattr(source_node, "enabled", True)),
            params=params,
            position=(
                float(source_node.position[0]) + delta_x,
                float(source_node.position[1]) + delta_y,
            ),
            metadata=dict(getattr(source_node, "metadata", {}) or {}),
            cv_mode=graph_spec_cv_mode(spec),
        )
        spec.nodes.append(pasted_node)
        node_id_map[str(source_node.id or "")] = str(pasted_node.id or "")
        pasted_nodes.append(pasted_node)

    for source_edge in (package.edges or []):
        source_id = node_id_map.get(str(source_edge.source_node_id or ""))
        target_id = node_id_map.get(str(source_edge.target_node_id or ""))
        if not source_id or not target_id:
            continue
        connect_result = connect_graph_nodes(
            spec,
            source_node_id=source_id,
            source_port_key=str(source_edge.source_port_key or ""),
            target_node_id=target_id,
            target_port_key=str(source_edge.target_port_key or ""),
        )
        if not connect_result.ok or connect_result.edge is None:
            spec.nodes = list(spec.nodes or [])[:nodes_before]
            spec.edges = list(spec.edges or [])[:edges_before]
            return MethodFlowPasteResult(
                False,
                "Clipboard connection could not be pasted: "
                + str(connect_result.message or "invalid connection"),
            )
        pasted_edge = connect_result.edge
        pasted_edge.enabled = bool(getattr(source_edge, "enabled", True))
        pasted_edge.metadata = dict(getattr(source_edge, "metadata", {}) or {})
        pasted_edges.append(pasted_edge)

    raw_frames = list((getattr(spec, "metadata", {}) or {}).get("comment_frames", []) or [])
    for source_frame in (package.frames or []):
        pasted_frame = CommentFrameSpec(
            id=str(uuid.uuid4()),
            title=str(source_frame.title or "Group"),
            comment=str(source_frame.comment or ""),
            position=(
                float(source_frame.position[0]) + delta_x,
                float(source_frame.position[1]) + delta_y,
            ),
            size=(
                float(source_frame.size[0]),
                float(source_frame.size[1]),
            ),
            color=str(source_frame.color or ""),
            metadata=dict(getattr(source_frame, "metadata", {}) or {}),
        )
        raw_frames.append(serialize_comment_frame(pasted_frame))
        pasted_frames.append(pasted_frame)
    if pasted_frames:
        metadata = dict(getattr(spec, "metadata", {}) or {})
        metadata["comment_frames"] = raw_frames
        spec.metadata = metadata

    return MethodFlowPasteResult(
        True,
        "Clipboard content pasted; existing unique graph boundary nodes were reused.",
        nodes=pasted_nodes,
        edges=pasted_edges,
        frames=pasted_frames,
    )
