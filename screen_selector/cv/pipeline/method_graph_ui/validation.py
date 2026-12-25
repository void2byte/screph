from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, List, Set

from .catalog import (
    get_graph_node_catalog,
    graph_spec_cv_mode,
    reconcile_graph_node_contracts,
)
from .extract_contours_contract import (
    EXTRACT_CONTOURS_CONFLICT_MODE,
    EXTRACT_CONTOURS_DISCONNECTED_MODE,
    EXTRACT_CONTOURS_IMAGE_MODE,
    EXTRACT_CONTOURS_MASK_MODE,
    extract_contours_input_mode,
    is_extract_contours_node,
)
from .models import (
    GraphEdgeSpec,
    GraphNodeSpec,
    GraphSpec,
    graph_node_is_active_for_spec,
    resolve_graph_output_binding,
)
from .execution_scope import collect_dependency_ids
from .reference_inputs import REFERENCE_IMAGE_PORTS
from ...methods.core.presentation_policy import (
    CVPresentationEligibility,
    validate_presentation_method,
)
from ...methods.core.registry import get_method_descriptor_by_step_type


@dataclass
class GraphNodeValidationReport:
    node_id: str
    node_type: str
    title: str
    compatible: bool = True
    in_execution: bool = True
    incoming_kinds: Set[str] = field(default_factory=set)
    available_inputs: Set[str] = field(default_factory=set)
    required_inputs: Set[str] = field(default_factory=set)
    optional_inputs: Set[str] = field(default_factory=set)
    required_input_ports: Set[str] = field(default_factory=set)
    optional_input_ports: Set[str] = field(default_factory=set)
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
    contract_changes: Dict[str, List[str]] = field(default_factory=dict)


@dataclass
class _LineageState:
    kind: str
    producer_node_ids: Set[str] = field(default_factory=set)
    image_anchor_ids: Set[str] = field(default_factory=set)
    mask_anchor_ids: Set[str] = field(default_factory=set)


_IMAGE_DERIVED_KINDS = {"mask", "contours", "detections", "elements", "text"}
_UNIQUE_NODE_TYPES = {
    "source_image",
    "source_point_prompt",
    "source_frame_stream",
    "result_output",
}


def analyze_presentation_graph_spec(spec: GraphSpec) -> CVPresentationEligibility:
    """Return the shared presentation-policy reason for method graph import."""
    cv_mode = graph_spec_cv_mode(spec)
    binding = resolve_graph_output_binding(spec)
    required_ids = None
    if str(spec.execution_family or "frame") == "frame" and binding.result_node_id:
        required_ids = collect_dependency_ids(
            (binding.result_node_id, binding.preview_node_id), _enabled_edges(spec)
        )
    found = 0
    for index, node in enumerate(tuple(getattr(spec, "nodes", ()) or ())):
        if not bool(getattr(node, "enabled", True)):
            continue
        if required_ids is not None and node.id not in required_ids:
            continue
        if node.node_type in {"graph_subgraph", "roi_map", "graph_repeat"}:
            from .composition_contracts import validate_definition
            try:
                _definition, body = validate_definition(node.params.get("definition"), compile_body=False)
            except (ValueError, TypeError) as exc:
                return CVPresentationEligibility.reject("nested_graph_invalid", str(exc))
            decision = analyze_presentation_graph_spec(body)
            if not decision.allowed:
                return decision
            found += 1
            continue
        descriptor = get_method_descriptor_by_step_type(
            str(getattr(node, "node_type", "") or ""),
            cv_mode=cv_mode,
        )
        if descriptor is None:
            continue  # structural graph nodes are validated by the graph validator
        found += 1
        decision = validate_presentation_method(descriptor, step_index=index)
        if not decision.allowed:
            return decision
    if not found:
        return CVPresentationEligibility.reject(
            "presentation_pipeline_empty",
            "Presentation graph has no enabled processing operations.",
        )
    return CVPresentationEligibility.allow("graph", found - 1)


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _normalize_role(role) -> str:
    return str(getattr(role, "value", role) or "").strip()


def _port_map(node: GraphNodeSpec, descriptor, *, outputs: bool) -> Dict[str, object]:
    attr = "outputs" if outputs else "inputs"
    # The method registry is the live contract. Persisted node port snapshots
    # are presentation data and may be stale or only partially populated.
    ports = getattr(descriptor, attr, ()) or getattr(node, attr, ())
    if node is not None and node.node_type in {"graph_subgraph", "roi_map", "graph_repeat", "graph_input"}:
        from .composition_contracts import composition_ports
        try:
            ports = composition_ports(node.node_type, node.params)[1 if outputs else 0]
        except (ValueError, TypeError):
            ports = ()
    if node is not None and node.node_type in {"python_code", "ai_request"}:
        from ...programmable.contracts import resolve_contract
        try:
            ports = getattr(resolve_contract(node.params, node.node_type), attr)
        except ValueError:
            ports = ()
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
        role == "method" or node_type in {"if_image", "merge_image", "image_blend", "graph_subgraph", "graph_repeat"}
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
        elif node_type in {"if_image", "merge_image", "image_blend", "graph_subgraph", "graph_repeat"} or role == "method":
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
        if isinstance(node, GraphNodeSpec)
        and graph_node_is_active_for_spec(spec, node)
    ]


def _enabled_edges(spec: GraphSpec) -> List[GraphEdgeSpec]:
    active_node_ids = {
        str(node.id or "")
        for node in _enabled_nodes(spec)
    }
    return [
        edge
        for edge in (spec.edges or [])
        if isinstance(edge, GraphEdgeSpec)
        and bool(edge.enabled)
        and str(edge.source_node_id or "") in active_node_ids
        and str(edge.target_node_id or "") in active_node_ids
    ]


def analyze_graph_spec(spec: GraphSpec) -> GraphValidationReport:
    """Block only errors on selected output paths; retain other diagnostics."""
    report = _analyze_complete_graph_spec(spec)
    if str(spec.execution_family or "frame") != "frame":
        return report
    binding = resolve_graph_output_binding(spec)
    required_ids = collect_dependency_ids(
        (binding.result_node_id, binding.preview_node_id), _enabled_edges(spec)
    )
    required_spec = replace(
        spec,
        nodes=[node for node in spec.nodes if node.id in required_ids],
        edges=[edge for edge in spec.edges if edge.target_node_id in required_ids],
    )
    required = _analyze_complete_graph_spec(required_spec)
    report.compatible = required.compatible
    report.warnings.extend(
        f"Unused branch: {issue}" for issue in report.issues if issue not in required.issues
    )
    report.issues = required.issues
    for node_id, node_report in report.node_reports.items():
        if node_id in required.node_reports:
            selected_report = required.node_reports[node_id]
            selected_report.warnings.extend(
                f"Unused branch: {issue}" for issue in node_report.issues
                if issue not in selected_report.issues
            )
            report.node_reports[node_id] = selected_report
        else:
            node_report.in_execution = False
            node_report.warnings.extend(f"Unused branch: {issue}" for issue in node_report.issues)
            node_report.issues.clear()
            node_report.compatible = True
            node_report.notes.append("Outside the selected result and preview paths; not executed.")
    # A cycle in unused work must not hide the selected output's ordering.
    report.ordered_node_ids = list(required.ordered_node_ids) + [
        node_id for node_id in report.ordered_node_ids if node_id not in required_ids
    ]
    return report


def _analyze_complete_graph_spec(spec: GraphSpec) -> GraphValidationReport:
    from .parameter_validation import validate_graph_node_params
    reconciliation = reconcile_graph_node_contracts(spec)
    spec = reconciliation.spec
    report = GraphValidationReport(
        contract_changes={
            change.node_id: list(change.changed_fields)
            for change in reconciliation.changes
        }
    )
    for change in reconciliation.changes:
        report.warnings.append(
            "Graph node contract differs from the current catalog: "
            f'"{change.node_id}" ({", ".join(change.changed_fields)}).'
        )
    catalog = get_graph_node_catalog(graph_spec_cv_mode(spec))
    node_by_id: Dict[str, GraphNodeSpec] = {}
    descriptor_by_node_id: Dict[str, object] = {}
    incoming_edges: Dict[str, List[GraphEdgeSpec]] = {}
    outgoing_edges: Dict[str, List[GraphEdgeSpec]] = {}
    edge_ids: Set[str] = set()
    unique_node_ids_by_type: Dict[str, List[str]] = {}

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
        node_type = str(getattr(node, "node_type", "") or "").strip()
        if node_type in _UNIQUE_NODE_TYPES:
            unique_node_ids_by_type.setdefault(node_type, []).append(node.id)

    for node_type, node_ids in unique_node_ids_by_type.items():
        if len(node_ids) > 1:
            report.compatible = False
            report.issues.append(
                f'Graph contains {len(node_ids)} enabled "{node_type}" nodes; only one is allowed.'
            )

    if str(spec.execution_family or "frame") == "frame":
        output_binding = resolve_graph_output_binding(spec)
        result_node = node_by_id.get(output_binding.result_node_id)
        if not output_binding.result_node_id:
            report.compatible = False
            report.issues.append(
                "Graph output binding has no result_node_id."
            )
        elif result_node is None:
            report.compatible = False
            report.issues.append(
                "Graph output binding points to a missing or disabled result "
                f'node "{output_binding.result_node_id}".'
            )
        elif str(result_node.node_type or "") != "result_output":
            report.compatible = False
            report.issues.append(
                "Graph output binding result_node_id must reference a "
                f'result_output node, got "{result_node.node_type}".'
            )

        if output_binding.preview_node_id:
            preview_node = node_by_id.get(output_binding.preview_node_id)
            if preview_node is None:
                report.compatible = False
                report.issues.append(
                    "Graph output binding points to a missing or disabled "
                    f'preview node "{output_binding.preview_node_id}".'
                )
            elif str(preview_node.node_type or "") != "preview_output":
                report.compatible = False
                report.issues.append(
                    "Graph output binding preview_node_id must reference a "
                    f'preview_output node, got "{preview_node.node_type}".'
                )
    for edge in _enabled_edges(spec):
        edge_id = str(getattr(edge, "id", "") or "").strip()
        if not edge_id:
            report.compatible = False
            report.issues.append("Found graph edge without id.")
        elif edge_id in edge_ids:
            report.compatible = False
            report.issues.append(f'Duplicate graph edge id: "{edge_id}".')
        else:
            edge_ids.add(edge_id)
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

        try:
            validate_graph_node_params(node.node_type, node.params, cv_mode=graph_spec_cv_mode(spec))
        except (ValueError, TypeError) as exc:
            node_report.compatible = False
            node_report.issues.append(str(exc))
            report.compatible = False

        if node.node_type in {"python_code", "ai_request"}:
            from ...programmable.contracts import resolve_contract
            try:
                resolve_contract(node.params, node.node_type)
            except ValueError as exc:
                node_report.compatible = False
                node_report.issues.append(str(exc))
                report.compatible = False
            if not incoming_edges.get(node.id):
                node_report.compatible = False
                node_report.issues.append("A custom method requires at least one connected input.")
                report.compatible = False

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
        node_report.required_input_ports = {
            str(port_key)
            for port_key, port in target_ports.items()
            if not bool(getattr(port, "optional", False))
        }
        node_report.optional_input_ports = {
            str(port_key)
            for port_key, port in target_ports.items()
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
        if bool(getattr(descriptor, "terminal", False)):
            downstream_method_ids = sorted(
                str(target_node.id or "")
                for edge in outgoing_edges.get(node.id, [])
                for target_node in (node_by_id.get(edge.target_node_id),)
                if target_node is not None
                and _normalize_role(getattr(target_node, "role", ""))
                == "method"
            )
            if downstream_method_ids:
                node_report.compatible = False
                node_report.issues.append(
                    "Terminal method cannot feed downstream method nodes: "
                    + ", ".join(downstream_method_ids)
                    + "."
                )
                report.compatible = False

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

        incoming_by_port: Dict[str, List[GraphEdgeSpec]] = {}
        for edge in incoming_edges.get(node.id, []):
            incoming_by_port.setdefault(str(edge.target_port_key or ""), []).append(edge)

        reference_binding = REFERENCE_IMAGE_PORTS.get(node.node_type)
        if reference_binding is not None:
            reference_port, path_param = reference_binding
            if not str(node.params.get(path_param, "") or "").strip():
                node_report.required_input_ports.add(reference_port)
                node_report.optional_input_ports.discard(reference_port)
            elif not incoming_by_port.get(reference_port):
                node_report.notes.append(
                    f"Reference image is loaded from {path_param}."
                )

        if is_extract_contours_node(node):
            input_mode = extract_contours_input_mode(spec, node.id)
            if input_mode in {
                EXTRACT_CONTOURS_MASK_MODE,
                EXTRACT_CONTOURS_IMAGE_MODE,
            }:
                inactive_mode = (
                    EXTRACT_CONTOURS_IMAGE_MODE
                    if input_mode == EXTRACT_CONTOURS_MASK_MODE
                    else EXTRACT_CONTOURS_MASK_MODE
                )
                node_report.required_input_ports = {input_mode}
                node_report.optional_input_ports = {inactive_mode}
                node_report.required_inputs = {input_mode}
                node_report.optional_inputs = {inactive_mode}
                if input_mode == EXTRACT_CONTOURS_IMAGE_MODE:
                    node_report.notes.append(
                        "Advanced image mode is active: grayscale, blur and Canny "
                        "preprocessing run before contour extraction."
                    )
            else:
                node_report.required_input_ports = set()
                node_report.required_inputs = set()
                node_report.compatible = False
                report.compatible = False
                if input_mode == EXTRACT_CONTOURS_CONFLICT_MODE:
                    node_report.issues.append(
                        'Connect only one contours input: either "mask" (standard) '
                        'or "image" (advanced).'
                    )
                elif input_mode == EXTRACT_CONTOURS_DISCONNECTED_MODE:
                    node_report.issues.append(
                        'Missing contours input: connect "mask" (standard) or '
                        '"image" (advanced).'
                    )

        if node.node_type == "logic_boolean" and node.params.get("operator", "and") != "not":
            node_report.required_input_ports.add("b")
            node_report.optional_input_ports.discard("b")

        missing_ports = {
            port_key
            for port_key in node_report.required_input_ports
            if not incoming_by_port.get(port_key)
        }
        if missing_ports:
            node_report.compatible = False
            node_report.issues.append(
                "Missing input ports: " + ", ".join(sorted(missing_ports))
            )
            report.compatible = False

        for port_key, port_edges in incoming_by_port.items():
            target_port = target_ports.get(port_key)
            if target_port is None or bool(getattr(target_port, "multi_input", False)):
                continue
            if len(port_edges) > 1:
                node_report.compatible = False
                node_report.issues.append(
                    f'Input port "{port_key}" has {len(port_edges)} incoming links but accepts only one.'
                )
                report.compatible = False

        if not incoming_edges.get(node.id) and node_report.required_inputs:
            node_report.warnings.append("Node is disconnected from upstream graph.")

    indegree: Dict[str, int] = {node_id: 0 for node_id in node_by_id}
    for edges in incoming_edges.values():
        for edge in edges:
            if edge.source_node_id in indegree and edge.target_node_id in indegree:
                indegree[edge.target_node_id] += 1

    queue = sorted(
        node_id for node_id, degree in indegree.items() if degree == 0
    )
    ordered: List[str] = []
    while queue:
        node_id = queue.pop(0)
        ordered.append(node_id)
        for edge in sorted(
            outgoing_edges.get(node_id, []),
            key=lambda item: (
                str(item.target_node_id or ""),
                str(item.target_port_key or ""),
                str(item.source_port_key or ""),
                str(item.id or ""),
            ),
        ):
            target_id = edge.target_node_id
            if target_id not in indegree:
                continue
            indegree[target_id] -= 1
            if indegree[target_id] == 0:
                queue.append(target_id)
                queue.sort()

    if len(ordered) != len(node_by_id):
        report.compatible = False
        report.issues.append("Graph contains a cycle or unresolved dependency loop.")

    if (
        str(spec.execution_family or "frame") == "temporal"
        and report.compatible
    ):
        try:
            from ...temporal.graph import temporal_graph_from_method_flow

            temporal_graph_from_method_flow(spec)
        except (TypeError, ValueError) as exc:
            report.compatible = False
            report.issues.append(f"Temporal graph compile failed: {exc}")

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
            reference_binding = REFERENCE_IMAGE_PORTS.get(node.node_type)
            if (
                reference_binding is not None
                and edge.target_port_key == reference_binding[0]
            ):
                # The secondary image has its own source and geometry. Method
                # outputs remain anchored to the primary image branch.
                continue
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
