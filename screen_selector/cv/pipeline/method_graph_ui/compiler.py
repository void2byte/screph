from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from .catalog import get_graph_node_catalog
from .models import GraphNodeRole, GraphSpec
from .validation import GraphValidationReport, analyze_graph_spec


@dataclass
class CompiledGraphNode:
    node_id: str
    node_type: str
    title: str
    role: str
    runtime_supported: bool = True
    runtime_note: str = ""


@dataclass
class CompiledGraphPlan:
    compatible: bool = True
    ordered_node_ids: List[str] = field(default_factory=list)
    ordered_method_node_ids: List[str] = field(default_factory=list)
    nodes: List[CompiledGraphNode] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    validation: GraphValidationReport | None = None
    linear_pipeline_exportable: bool = False


def _count_linear_method_links(spec: GraphSpec) -> tuple[Dict[str, int], Dict[str, int]]:
    incoming: Dict[str, int] = {}
    outgoing: Dict[str, int] = {}
    node_role_by_id = {
        node.id: str(getattr(node.role, "value", node.role) or "")
        for node in (spec.nodes or [])
    }
    for edge in (spec.edges or []):
        if not getattr(edge, "enabled", True):
            continue
        src_role = node_role_by_id.get(edge.source_node_id)
        dst_role = node_role_by_id.get(edge.target_node_id)
        if src_role == GraphNodeRole.METHOD.value and dst_role == GraphNodeRole.METHOD.value:
            outgoing[edge.source_node_id] = outgoing.get(edge.source_node_id, 0) + 1
            incoming[edge.target_node_id] = incoming.get(edge.target_node_id, 0) + 1
    return incoming, outgoing


def compile_graph_spec(spec: GraphSpec) -> CompiledGraphPlan:
    validation = analyze_graph_spec(spec)
    catalog = get_graph_node_catalog()
    plan = CompiledGraphPlan(
        compatible=bool(validation.compatible),
        ordered_node_ids=list(validation.ordered_node_ids),
        issues=list(validation.issues),
        warnings=list(validation.warnings),
        validation=validation,
    )

    enabled_nodes = {
        node.id: node for node in (spec.nodes or []) if getattr(node, "enabled", True)
    }

    for node_id in validation.ordered_node_ids:
        node = enabled_nodes.get(node_id)
        if node is None:
            continue
        descriptor = catalog.get(node.node_type)
        role = str(getattr(node.role, "value", node.role) or "")
        runtime_supported = (
            bool(getattr(descriptor, "runtime_supported", True))
            if descriptor
            else False
        )
        runtime_note = (
            str(getattr(descriptor, "runtime_note", "") or "")
            if descriptor
            else "Unknown graph node."
        )
        plan.nodes.append(
            CompiledGraphNode(
                node_id=node.id,
                node_type=node.node_type,
                title=node.title,
                role=role,
                runtime_supported=runtime_supported,
                runtime_note=runtime_note,
            )
        )
        if role == GraphNodeRole.METHOD.value:
            plan.ordered_method_node_ids.append(node.id)
        if descriptor is not None and not descriptor.runtime_supported and runtime_note:
            plan.warnings.append(f"{node.title}: {runtime_note}")

    incoming, outgoing = _count_linear_method_links(spec)
    method_nodes = [
        node
        for node in enabled_nodes.values()
        if str(getattr(node.role, "value", node.role) or "")
        == GraphNodeRole.METHOD.value
    ]
    is_linear = True
    starts = 0
    for node in method_nodes:
        in_degree = incoming.get(node.id, 0)
        out_degree = outgoing.get(node.id, 0)
        if in_degree > 1 or out_degree > 1:
            is_linear = False
            break
        if in_degree == 0:
            starts += 1
    if method_nodes and starts != 1:
        is_linear = False

    disallowed_roles = {
        GraphNodeRole.CONTROL.value,
        GraphNodeRole.UTILITY.value,
    }
    if any(
        str(getattr(node.role, "value", node.role) or "") in disallowed_roles
        for node in enabled_nodes.values()
    ):
        is_linear = False

    plan.linear_pipeline_exportable = bool(validation.compatible and is_linear)
    return plan
