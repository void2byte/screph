from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from .catalog import build_graph_node, graph_spec_cv_mode, reconcile_graph_node_contracts
from .execution_scope import active_graph_edges
from .edit_ops import connect_graph_nodes, remove_graph_node
from .lock_state import is_graph_node_locked
from .models import (
    GraphEdgeSpec,
    GraphNodeRole,
    GraphNodeSpec,
    GraphOutputBinding,
    GraphSpec,
    graph_node_is_active_for_spec,
    resolve_graph_output_binding,
)
from screph_process.messages import translate


@dataclass(frozen=True)
class GraphRepairSuggestion:
    repair_id: str
    title: str
    description: str = ""
    severity: str = "warning"
    kind: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphRepairResult:
    ok: bool
    message: str = ""
    changed: bool = False
    selected_node_ids: List[str] = field(default_factory=list)
    selected_edge_ids: List[str] = field(default_factory=list)


def _enabled_nodes(spec: GraphSpec) -> list[GraphNodeSpec]:
    return [node for node in spec.nodes if graph_node_is_active_for_spec(spec, node)]


def _find_invalid_edges(spec: GraphSpec) -> list[GraphEdgeSpec]:
    nodes = {node.id: node for node in _enabled_nodes(spec)}
    inputs = {(node.id, port.key): port.kind for node in nodes.values() for port in node.inputs}
    outputs = {(node.id, port.key): port.kind for node in nodes.values() for port in node.outputs}
    invalid = []
    for edge in active_graph_edges(spec):
        kind = outputs.get((edge.source_node_id, edge.source_port_key))
        if not kind or kind != inputs.get((edge.target_node_id, edge.target_port_key)):
            invalid.append(edge)
    return invalid


def _find_orphan_nodes(spec: GraphSpec) -> list[GraphNodeSpec]:
    # An authored connection counts even when its branch is temporarily disabled.
    linked = {node_id for edge in spec.edges for node_id in (edge.source_node_id, edge.target_node_id)}
    return [
        node for node in _enabled_nodes(spec)
        if node.id not in linked and not is_graph_node_locked(node)
        and node.role not in {GraphNodeRole.SOURCE, GraphNodeRole.SINK}
    ]


def _find_result_output_candidate(spec: GraphSpec) -> dict[str, Any] | None:
    if spec.execution_family != "frame":
        return None
    enabled_nodes = _enabled_nodes(spec)
    result_nodes = [node for node in enabled_nodes if node.node_type == "result_output"]
    result_ids = {node.id for node in result_nodes}
    if any(edge.target_node_id in result_ids for edge in active_graph_edges(spec)):
        return None
    reusable_result = next((node for node in result_nodes if not is_graph_node_locked(node)), None)
    if result_nodes and reusable_result is None:
        return None

    kind_priority = ("elements", "detections", "text", "values", "contours", "mask", "image", "preview")
    for node in reversed(enabled_nodes):
        if is_graph_node_locked(node) or node.role == GraphNodeRole.SINK:
            continue
        chosen_port = next(
            (port for kind in kind_priority for port in node.outputs if port.kind == kind), None
        )
        if chosen_port is None:
            continue
        return {
            "source_node_id": str(node.id or ""),
            "source_port_key": str(getattr(chosen_port, "key", "") or ""),
            "source_kind": str(getattr(chosen_port, "kind", "") or ""),
            "existing_result_node_id": str(getattr(reusable_result, "id", "") or ""),
        }
    return None


def suggest_graph_repairs(spec: GraphSpec) -> list[GraphRepairSuggestion]:
    spec = reconcile_graph_node_contracts(spec).spec
    suggestions: list[GraphRepairSuggestion] = []

    invalid_edges = _find_invalid_edges(spec)
    if invalid_edges:
        suggestions.append(
            GraphRepairSuggestion(
                repair_id="remove_invalid_edges",
                title=f"Remove invalid edges ({len(invalid_edges)})",
                description=(
                    "Delete connections that reference missing nodes/ports or have incompatible kinds."
                ),
                severity="blocker",
                kind="remove_invalid_edges",
                metadata={"edge_ids": [str(edge.id or "") for edge in invalid_edges]},
            )
        )

    orphan_nodes = _find_orphan_nodes(spec)
    if orphan_nodes:
        preview_titles = ", ".join(str(node.title or node.node_type or "Node") for node in orphan_nodes[:3])
        if len(orphan_nodes) > 3:
            preview_titles += f", and {len(orphan_nodes) - 3} more"
        suggestions.append(
            GraphRepairSuggestion(
                repair_id="remove_orphan_nodes",
                title=f"Remove orphan nodes ({len(orphan_nodes)})",
                description=f"Delete isolated nodes with no incoming or outgoing edges: {preview_titles}.",
                severity="warning",
                kind="remove_orphan_nodes",
                metadata={"node_ids": [str(node.id or "") for node in orphan_nodes]},
            )
        )

    candidate = _find_result_output_candidate(spec)
    if candidate is not None:
        source_node = next(
            (node for node in _enabled_nodes(spec) if str(node.id or "") == str(candidate.get("source_node_id") or "")),
            None,
        )
        if source_node is not None:
            result_target = str(candidate.get("existing_result_node_id") or "")
            title = (
                translate(
                    "CVMessages",
                    "Подключить существующий «Выход результата» к {title}:{source_port_key}",
                ).format(title=source_node.title, source_port_key=candidate['source_port_key'])
                if result_target
                else translate(
                    "CVMessages",
                    "Добавить «Выход результата» от {title}:{source_port_key}",
                ).format(title=source_node.title, source_port_key=candidate['source_port_key'])
            )
            description = (
                "Create or reconnect a result sink so the graph exposes a final output."
            )
            suggestions.append(
                GraphRepairSuggestion(
                    repair_id="ensure_result_output",
                    title=title,
                    description=description,
                    severity="note",
                    kind="ensure_result_output",
                    metadata=dict(candidate),
                )
            )

    return suggestions


def apply_graph_repair(spec: GraphSpec, suggestion: GraphRepairSuggestion | None) -> GraphRepairResult:
    suggestion = suggestion or GraphRepairSuggestion("", "")
    kind = str(getattr(suggestion, "kind", "") or "").strip()
    metadata = dict(getattr(suggestion, "metadata", {}) or {})

    if kind == "remove_invalid_edges":
        edge_ids = {str(item or "").strip() for item in (metadata.get("edge_ids") or []) if str(item or "").strip()}
        if not edge_ids:
            return GraphRepairResult(False, "No invalid edges were provided.")
        before_count = len(spec.edges or [])
        spec.edges = [
            edge
            for edge in (spec.edges or [])
            if str(getattr(edge, "id", "") or "") not in edge_ids
        ]
        removed = before_count - len(spec.edges or [])
        return GraphRepairResult(
            ok=removed > 0,
            changed=removed > 0,
            message=f"Removed {removed} invalid edge(s)." if removed else "No invalid edges were removed.",
        )

    if kind == "remove_orphan_nodes":
        node_ids = [str(item or "").strip() for item in (metadata.get("node_ids") or []) if str(item or "").strip()]
        if not node_ids:
            return GraphRepairResult(False, "No orphan nodes were provided.")
        removable_ids = {
            str(node.id or "")
            for node in _find_orphan_nodes(spec)
        }
        removed = 0
        for node_id in node_ids:
            if node_id not in removable_ids:
                continue
            result = remove_graph_node(spec, node_id)
            if result.ok:
                removed += 1
        return GraphRepairResult(
            ok=removed > 0,
            changed=removed > 0,
            message=f"Removed {removed} orphan node(s)." if removed else "No orphan nodes were removed.",
        )

    if kind == "ensure_result_output":
        source_node_id = str(metadata.get("source_node_id") or "").strip()
        source_port_key = str(metadata.get("source_port_key") or "").strip()
        source_kind = str(metadata.get("source_kind") or "").strip()
        if not source_node_id or not source_port_key or not source_kind:
            return GraphRepairResult(False, "Missing source node/port for result-output repair.")
        target_node_id = str(metadata.get("existing_result_node_id") or "").strip()
        selected_node_ids: list[str] = []
        source_node = next(
            (node for node in _enabled_nodes(spec) if str(node.id or "") == source_node_id),
            None,
        )
        if source_node is None:
            return GraphRepairResult(False, "The source node for the result-output repair was not found.")
        if not target_node_id:
            position = (float(source_node.position[0]) + 300.0, float(source_node.position[1]))
            target_node = build_graph_node(
                "result_output",
                position=position,
                cv_mode=graph_spec_cv_mode(spec),
            )
            spec.nodes.append(target_node)
            target_node_id = str(target_node.id or "")
            selected_node_ids.append(target_node_id)
        binding = resolve_graph_output_binding(spec)
        spec.output_binding = GraphOutputBinding(
            result_node_id=target_node_id,
            preview_node_id=binding.preview_node_id,
        )
        connect_result = connect_graph_nodes(
            spec,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=source_kind,
        )
        if not connect_result.ok:
            return GraphRepairResult(False, connect_result.message)
        if connect_result.edge is not None:
            return GraphRepairResult(
                ok=True,
                changed=True,
                message="Result output repaired.",
                selected_node_ids=selected_node_ids or [target_node_id],
                selected_edge_ids=[str(connect_result.edge.id or "")],
            )
        return GraphRepairResult(True, "Result output repaired.", changed=True, selected_node_ids=selected_node_ids or [target_node_id])

    return GraphRepairResult(False, "Unknown repair suggestion.")
