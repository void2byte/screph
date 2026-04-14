from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set

from .catalog import get_graph_node_catalog
from .models import GraphEdgeSpec, GraphNodeSpec, GraphSpec


@dataclass
class GraphNodeValidationReport:
    node_id: str
    node_type: str
    title: str
    compatible: bool = True
    incoming_kinds: Set[str] = field(default_factory=set)
    available_inputs: Set[str] = field(default_factory=set)
    required_inputs: Set[str] = field(default_factory=set)
    optional_inputs: Set[str] = field(default_factory=set)
    outputs: Set[str] = field(default_factory=set)
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    stale_inputs: Set[str] = field(default_factory=set)
    invalidates: Set[str] = field(default_factory=set)
    adapter_suggestions: List[str] = field(default_factory=list)


@dataclass
class GraphValidationReport:
    compatible: bool = True
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    ordered_node_ids: List[str] = field(default_factory=list)
    node_reports: Dict[str, GraphNodeValidationReport] = field(default_factory=dict)


@dataclass
class _LineageState:
    kind: str
    producer_node_ids: Set[str] = field(default_factory=set)
    image_anchor_ids: Set[str] = field(default_factory=set)
    mask_anchor_ids: Set[str] = field(default_factory=set)


_IMAGE_DERIVED_KINDS = {"mask", "contours", "detections", "elements", "text"}


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _normalize_role(role) -> str:
    return str(getattr(role, "value", role) or "").strip()


def _port_map(node: GraphNodeSpec, descriptor, *, outputs: bool) -> Dict[str, object]:
    attr = "outputs" if outputs else "inputs"
    ports = getattr(node, attr, ()) or getattr(descriptor, attr, ())
    return {
        str(getattr(port, "key", "") or "").strip(): port
        for port in (ports or ())
        if str(getattr(port, "key", "") or "").strip()
    }


def _clone_lineage(entry: _LineageState | None, *, kind: str | None = None) -> _LineageState:
    if entry is None:
        return _LineageState(kind=str(kind or "").strip())
    return _LineageState(
        kind=str(kind or entry.kind or "").strip(),
        producer_node_ids=set(entry.producer_node_ids or set()),
        image_anchor_ids=set(entry.image_anchor_ids or set()),
        mask_anchor_ids=set(entry.mask_anchor_ids or set()),
    )


def _merge_lineages(kind: str, entries: List[_LineageState]) -> _LineageState:
    merged = _LineageState(kind=str(kind or "").strip())
    for entry in entries:
        if entry is None:
            continue
        merged.producer_node_ids.update(set(entry.producer_node_ids or set()))
        merged.image_anchor_ids.update(set(entry.image_anchor_ids or set()))
        merged.mask_anchor_ids.update(set(entry.mask_anchor_ids or set()))
    return merged


def _make_lineage(
    kind: str,
    *,
    producer_node_ids: Set[str] | None = None,
    image_anchor_ids: Set[str] | None = None,
    mask_anchor_ids: Set[str] | None = None,
) -> _LineageState:
    return _LineageState(
        kind=str(kind or "").strip(),
        producer_node_ids=set(producer_node_ids or set()),
        image_anchor_ids=set(image_anchor_ids or set()),
        mask_anchor_ids=set(mask_anchor_ids or set()),
    )


def _collect_image_anchors(incoming_by_kind: Dict[str, _LineageState]) -> Set[str]:
    anchors: Set[str] = set()
    for kind in ("image", "mask", "contours", "detections", "elements", "text"):
        entry = incoming_by_kind.get(kind)
        if entry is not None:
            anchors.update(set(entry.image_anchor_ids or set()))
    return anchors


def _format_kinds(kinds: Set[str]) -> str:
    return ", ".join(sorted(str(item or "").strip() for item in kinds if str(item or "").strip()))


def _append_unique(messages: List[str], message: str) -> None:
    normalized = str(message or "").strip()
    if normalized and normalized not in messages:
        messages.append(normalized)


def _detect_invalidated_kinds(
    node: GraphNodeSpec,
    *,
    output_kinds: Set[str],
) -> Set[str]:
    node_type = str(getattr(node, "node_type", "") or "").strip()
    role = _normalize_role(getattr(node, "role", ""))
    invalidated: Set[str] = set()
    if "mask" in output_kinds and "contours" not in output_kinds and node_type != "reroute_mask":
        invalidated.add("contours")
    if "image" in output_kinds and (
        role == "method" or node_type in {"if_image", "merge_image"}
    ):
        invalidated.update(_IMAGE_DERIVED_KINDS)
    return invalidated


def _append_invalidation_notes(node_report: GraphNodeValidationReport) -> None:
    invalidated = set(node_report.invalidates or set())
    if not invalidated:
        return
    if "mask" in set(node_report.outputs or set()) and "contours" in invalidated:
        _append_unique(
            node_report.notes,
            "This node emits a new mask without refreshed contours. Downstream contours from older branches will be stale until contours are recomputed.",
        )
    image_invalidated = invalidated.intersection(_IMAGE_DERIVED_KINDS)
    if image_invalidated and image_invalidated != {"contours"}:
        _append_unique(
            node_report.notes,
            "This node emits a new image state. Downstream derived data from older image branches may be stale until recomputed.",
        )


def _append_adapter_suggestions(node_report: GraphNodeValidationReport) -> None:
    stale_inputs = set(node_report.stale_inputs or set())
    invalidates = set(node_report.invalidates or set())
    outputs = set(node_report.outputs or set())

    if "mask" in outputs and "contours" in invalidates:
        _append_unique(
            node_report.adapter_suggestions,
            "If downstream logic uses contours, add a contours-producing step after this mask branch before consuming contours.",
        )
    if "image" in outputs:
        if "mask" in invalidates:
            _append_unique(
                node_report.adapter_suggestions,
                "If downstream logic still depends on the previous image branch, recompute mask data after this image branch.",
            )
        if "contours" in invalidates:
            _append_unique(
                node_report.adapter_suggestions,
                "If downstream logic still depends on contours, recompute contours after this image branch.",
            )
        if "detections" in invalidates:
            _append_unique(
                node_report.adapter_suggestions,
                "If downstream logic still depends on detections, rerun a detection-producing step after this image branch.",
            )
        if "elements" in invalidates:
            _append_unique(
                node_report.adapter_suggestions,
                "If downstream logic still depends on elements, rerun an element-extraction step after this image branch.",
            )
        if "text" in invalidates:
            _append_unique(
                node_report.adapter_suggestions,
                "If downstream logic still depends on OCR/text, rerun a text-producing step after this image branch.",
            )

    if {"mask", "contours"}.issubset(stale_inputs):
        _append_unique(
            node_report.adapter_suggestions,
            "Use contours generated from the newest mask branch, or insert a contours step right after that branch.",
        )
    if {"image", "mask"}.issubset(stale_inputs):
        _append_unique(
            node_report.adapter_suggestions,
            "Do not mix mask data from an older image state with the current image branch. Recompute mask after the current image state.",
        )
    if {"image", "detections"}.issubset(stale_inputs):
        _append_unique(
            node_report.adapter_suggestions,
            "Do not mix detections from an older image state with the current image branch. Recompute detections after the current image state.",
        )
    if {"image", "elements"}.issubset(stale_inputs):
        _append_unique(
            node_report.adapter_suggestions,
            "Do not mix elements from an older image state with the current image branch. Recompute elements after the current image state.",
        )
    if {"image", "text"}.issubset(stale_inputs):
        _append_unique(
            node_report.adapter_suggestions,
            "Do not mix OCR/text from an older image state with the current image branch. Recompute text after the current image state.",
        )


def _append_staleness_warnings(
    node_report: GraphNodeValidationReport,
    incoming_by_kind: Dict[str, _LineageState],
) -> None:
    image_entry = incoming_by_kind.get("image")
    mask_entry = incoming_by_kind.get("mask")
    contours_entry = incoming_by_kind.get("contours")

    if (
        mask_entry is not None
        and contours_entry is not None
        and mask_entry.mask_anchor_ids
        and contours_entry.mask_anchor_ids
        and mask_entry.mask_anchor_ids.isdisjoint(contours_entry.mask_anchor_ids)
    ):
        node_report.stale_inputs.update({"mask", "contours"})
        _append_unique(
            node_report.warnings,
            "Mask and contours come from different mask states. Recompute contours after the current mask branch.",
        )

    if image_entry is None or not image_entry.image_anchor_ids:
        return

    for kind, label in (
        ("mask", "mask"),
        ("contours", "contours"),
        ("detections", "detections"),
        ("elements", "elements"),
        ("text", "text"),
    ):
        entry = incoming_by_kind.get(kind)
        if entry is None or not entry.image_anchor_ids:
            continue
        if image_entry.image_anchor_ids.isdisjoint(entry.image_anchor_ids):
            node_report.stale_inputs.update({"image", kind})
            _append_unique(
                node_report.warnings,
                f'Image and {label} come from different image states. Recompute {label} after the current image branch.',
            )


def _derive_output_lineages(
    node: GraphNodeSpec,
    *,
    output_ports: Dict[str, object],
    incoming_by_kind: Dict[str, _LineageState],
) -> Dict[str, _LineageState]:
    node_id = str(getattr(node, "id", "") or "").strip()
    node_type = str(getattr(node, "node_type", "") or "").strip()
    role = _normalize_role(getattr(node, "role", ""))
    result: Dict[str, _LineageState] = {}
    output_kinds = {
        _normalize_kind(getattr(port, "kind", ""))
        for port in output_ports.values()
        if _normalize_kind(getattr(port, "kind", ""))
    }

    image_entry = incoming_by_kind.get("image")
    mask_entry = incoming_by_kind.get("mask")
    contours_entry = incoming_by_kind.get("contours")
    base_image_anchors = _collect_image_anchors(incoming_by_kind)

    output_mask_lineage: _LineageState | None = None
    if "mask" in output_kinds:
        if node_type == "reroute_mask" and mask_entry is not None:
            output_mask_lineage = _clone_lineage(mask_entry, kind="mask")
        elif node_type in {"if_mask", "merge_mask"}:
            output_mask_lineage = _make_lineage(
                "mask",
                producer_node_ids={node_id},
                image_anchor_ids=set(base_image_anchors),
                mask_anchor_ids={node_id},
            )
        else:
            output_mask_lineage = _make_lineage(
                "mask",
                producer_node_ids={node_id},
                image_anchor_ids=set(base_image_anchors),
                mask_anchor_ids={node_id},
            )

    output_image_lineage: _LineageState | None = None
    if "image" in output_kinds:
        if node_type == "source_image":
            output_image_lineage = _make_lineage(
                "image",
                producer_node_ids={node_id},
                image_anchor_ids={node_id},
            )
        elif node_type == "reroute_image" and image_entry is not None:
            output_image_lineage = _clone_lineage(image_entry, kind="image")
        elif node_type in {"if_image", "merge_image"} or role == "method":
            output_image_lineage = _make_lineage(
                "image",
                producer_node_ids={node_id},
                image_anchor_ids={node_id},
            )
        else:
            output_image_lineage = _make_lineage(
                "image",
                producer_node_ids={node_id},
                image_anchor_ids=set(base_image_anchors or {node_id}),
            )

    output_contours_lineage: _LineageState | None = None
    if "contours" in output_kinds:
        if node_type == "reroute_contours" and contours_entry is not None:
            output_contours_lineage = _clone_lineage(contours_entry, kind="contours")
        else:
            contour_image_anchors: Set[str] = set()
            contour_mask_anchors: Set[str] = set()
            if output_mask_lineage is not None:
                contour_image_anchors.update(set(output_mask_lineage.image_anchor_ids or set()))
                contour_mask_anchors.update(set(output_mask_lineage.mask_anchor_ids or set()))
            elif mask_entry is not None:
                contour_image_anchors.update(set(mask_entry.image_anchor_ids or set()))
                contour_mask_anchors.update(set(mask_entry.mask_anchor_ids or set()))
            else:
                contour_image_anchors.update(set(base_image_anchors))
            output_contours_lineage = _make_lineage(
                "contours",
                producer_node_ids={node_id},
                image_anchor_ids=contour_image_anchors,
                mask_anchor_ids=contour_mask_anchors,
            )

    for port_key, port in output_ports.items():
        kind = _normalize_kind(getattr(port, "kind", ""))
        if not kind:
            continue
        if kind == "image":
            result[port_key] = _clone_lineage(output_image_lineage, kind="image")
        elif kind == "mask":
            result[port_key] = _clone_lineage(output_mask_lineage, kind="mask")
        elif kind == "contours":
            result[port_key] = _clone_lineage(output_contours_lineage, kind="contours")
        elif kind in {"detections", "elements", "text"}:
            result[port_key] = _make_lineage(
                kind,
                producer_node_ids={node_id},
                image_anchor_ids=set(
                    (output_image_lineage.image_anchor_ids if output_image_lineage is not None else set())
                    or base_image_anchors
                ),
            )
        elif kind == "point_prompt":
            result[port_key] = _make_lineage(kind, producer_node_ids={node_id})
        elif kind == "bool":
            result[port_key] = _make_lineage(kind, producer_node_ids={node_id})
        else:
            result[port_key] = _make_lineage(
                kind,
                producer_node_ids={node_id},
                image_anchor_ids=set(base_image_anchors),
            )
    return result


def _enabled_nodes(spec: GraphSpec) -> List[GraphNodeSpec]:
    return [
        node
        for node in (spec.nodes or [])
        if isinstance(node, GraphNodeSpec) and bool(node.enabled)
    ]


def _enabled_edges(spec: GraphSpec) -> List[GraphEdgeSpec]:
    return [
        edge
        for edge in (spec.edges or [])
        if isinstance(edge, GraphEdgeSpec) and bool(edge.enabled)
    ]


def analyze_graph_spec(spec: GraphSpec) -> GraphValidationReport:
    report = GraphValidationReport()
    catalog = get_graph_node_catalog()
    node_by_id: Dict[str, GraphNodeSpec] = {}
    descriptor_by_node_id: Dict[str, object] = {}
    incoming_edges: Dict[str, List[GraphEdgeSpec]] = {}
    outgoing_edges: Dict[str, List[GraphEdgeSpec]] = {}

    for node in _enabled_nodes(spec):
        if not node.id:
            report.compatible = False
            report.issues.append("Found graph node without id.")
            continue
        if node.id in node_by_id:
            report.compatible = False
            report.issues.append(f'Duplicate graph node id: "{node.id}".')
            continue
        node_by_id[node.id] = node
        incoming_edges[node.id] = []
        outgoing_edges[node.id] = []

    for edge in _enabled_edges(spec):
        source = node_by_id.get(edge.source_node_id)
        target = node_by_id.get(edge.target_node_id)
        if source is None:
            report.compatible = False
            report.issues.append(
                f'Edge "{edge.id}" points to missing source node "{edge.source_node_id}".'
            )
            continue
        if target is None:
            report.compatible = False
            report.issues.append(
                f'Edge "{edge.id}" points to missing target node "{edge.target_node_id}".'
            )
            continue
        outgoing_edges[source.id].append(edge)
        incoming_edges[target.id].append(edge)

    for node in node_by_id.values():
        descriptor = catalog.get(node.node_type)
        descriptor_by_node_id[node.id] = descriptor
        node_report = GraphNodeValidationReport(
            node_id=node.id,
            node_type=node.node_type,
            title=node.title,
        )
        report.node_reports[node.id] = node_report

        if descriptor is None:
            node_report.compatible = False
            node_report.issues.append(f'Unknown graph node type: "{node.node_type}".')
            report.compatible = False
            continue

        source_ports = _port_map(node, descriptor, outputs=True)
        target_ports = _port_map(node, descriptor, outputs=False)
        node_report.required_inputs = {
            _normalize_kind(port.kind)
            for port in target_ports.values()
            if not bool(getattr(port, "optional", False))
        }
        node_report.optional_inputs = {
            _normalize_kind(port.kind)
            for port in target_ports.values()
            if bool(getattr(port, "optional", False))
        }
        node_report.outputs = {
            _normalize_kind(port.kind)
            for port in source_ports.values()
            if _normalize_kind(port.kind)
        }

        if descriptor.runtime_note:
            node_report.notes.append(descriptor.runtime_note)
        if not descriptor.runtime_supported:
            node_report.warnings.append(
                "Execution is modeled but not wired into runtime yet."
            )

        for edge in outgoing_edges.get(node.id, []):
            source_port = source_ports.get(edge.source_port_key)
            target_node = node_by_id.get(edge.target_node_id)
            target_descriptor = (
                catalog.get(target_node.node_type) if target_node is not None else None
            )
            target_port_map = _port_map(target_node, target_descriptor, outputs=False)
            target_port = target_port_map.get(edge.target_port_key)

            if source_port is None:
                report.compatible = False
                node_report.compatible = False
                node_report.issues.append(
                    f'Unknown output port "{edge.source_port_key}" on "{node.title}".'
                )
                continue
            if target_port is None:
                report.compatible = False
                node_report.compatible = False
                node_report.issues.append(
                    f'Edge targets unknown input port "{edge.target_port_key}" on "{getattr(target_node, "title", edge.target_node_id)}".'
                )
                continue
            if _normalize_kind(source_port.kind) != _normalize_kind(target_port.kind):
                report.compatible = False
                node_report.compatible = False
                node_report.issues.append(
                    f'Port kind mismatch: "{_normalize_kind(source_port.kind)}" -> "{_normalize_kind(target_port.kind)}".'
                )

        for edge in incoming_edges.get(node.id, []):
            source_node = node_by_id.get(edge.source_node_id)
            source_descriptor = (
                catalog.get(source_node.node_type) if source_node is not None else None
            )
            source_port_map = _port_map(source_node, source_descriptor, outputs=True)
            source_port = source_port_map.get(edge.source_port_key)
            if source_port is not None:
                node_report.incoming_kinds.add(_normalize_kind(source_port.kind))

        missing_inputs = {
            kind
            for kind in node_report.required_inputs
            if kind not in node_report.incoming_kinds
        }
        if missing_inputs:
            node_report.compatible = False
            node_report.issues.append(
                "Missing inputs: " + ", ".join(sorted(missing_inputs))
            )
            report.compatible = False

        if not incoming_edges.get(node.id) and node_report.required_inputs:
            node_report.warnings.append("Node is disconnected from upstream graph.")

    indegree: Dict[str, int] = {node_id: 0 for node_id in node_by_id}
    for edges in incoming_edges.values():
        for edge in edges:
            if edge.source_node_id in indegree and edge.target_node_id in indegree:
                indegree[edge.target_node_id] += 1

    queue = [node_id for node_id, degree in indegree.items() if degree == 0]
    ordered: List[str] = []
    while queue:
        node_id = queue.pop(0)
        ordered.append(node_id)
        for edge in outgoing_edges.get(node_id, []):
            target_id = edge.target_node_id
            if target_id not in indegree:
                continue
            indegree[target_id] -= 1
            if indegree[target_id] == 0:
                queue.append(target_id)

    if len(ordered) != len(node_by_id):
        report.compatible = False
        report.issues.append("Graph contains a cycle or unresolved dependency loop.")

    output_lineage_by_port: Dict[tuple[str, str], _LineageState] = {}
    for node_id in ordered:
        node = node_by_id.get(node_id)
        descriptor = descriptor_by_node_id.get(node_id)
        node_report = report.node_reports.get(node_id)
        if node is None or descriptor is None or node_report is None:
            continue

        input_ports = _port_map(node, descriptor, outputs=False)
        output_ports = _port_map(node, descriptor, outputs=True)
        incoming_lineages_by_kind: Dict[str, List[_LineageState]] = {}
        for edge in incoming_edges.get(node_id, []):
            source_key = (str(edge.source_node_id or "").strip(), str(edge.source_port_key or "").strip())
            lineage = output_lineage_by_port.get(source_key)
            target_port = input_ports.get(str(edge.target_port_key or "").strip())
            target_kind = _normalize_kind(getattr(target_port, "kind", "")) if target_port is not None else ""
            if lineage is None or not target_kind:
                continue
            incoming_lineages_by_kind.setdefault(target_kind, []).append(
                _clone_lineage(lineage, kind=target_kind)
            )

        incoming_union_by_kind = {
            kind: _merge_lineages(kind, entries)
            for kind, entries in incoming_lineages_by_kind.items()
            if entries
        }
        node_report.available_inputs.update(set(incoming_union_by_kind.keys()))
        _append_staleness_warnings(node_report, incoming_union_by_kind)

        node_report.invalidates.update(
            _detect_invalidated_kinds(node, output_kinds=set(node_report.outputs or set()))
        )
        _append_invalidation_notes(node_report)
        _append_adapter_suggestions(node_report)

        derived_outputs = _derive_output_lineages(
            node,
            output_ports=output_ports,
            incoming_by_kind=incoming_union_by_kind,
        )
        for port_key, lineage in derived_outputs.items():
            output_lineage_by_port[(node_id, port_key)] = lineage

    report.ordered_node_ids = ordered
    return report
