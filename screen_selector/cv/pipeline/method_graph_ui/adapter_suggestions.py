from __future__ import annotations

from dataclasses import dataclass

from .catalog import GraphNodeDescriptor, get_graph_node_catalog, graph_spec_cv_mode
from .models import GraphNodeSpec, GraphSpec


@dataclass(frozen=True)
class GraphAdapterCandidate:
    node_type: str
    title: str
    source_kind: str
    source_node_id: str
    source_port_key: str
    input_port_key: str
    output_kind: str
    output_port_key: str
    target_node_id: str
    target_port_key: str
    reason: str = ""


_PREFERRED_ADAPTERS: dict[tuple[str, str], tuple[str, ...]] = {
    ("mask", "contours"): ("extract_contours",),
    ("image", "detections"): ("yolo_seg",),
    ("image", "elements"): ("omniparser",),
    ("image", "text"): ("text_ocr",),
}

_TARGET_SOURCE_PREFERENCES: dict[str, tuple[str, ...]] = {
    "contours": ("mask", "image"),
    "mask": ("image",),
    "detections": ("image",),
    "elements": ("image",),
    "text": ("image",),
}


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _port_map(node: GraphNodeSpec | None, descriptor: GraphNodeDescriptor | None, *, outputs: bool):
    attr = "outputs" if outputs else "inputs"
    ports = getattr(node, attr, ()) or getattr(descriptor, attr, ())
    return {
        str(getattr(port, "key", "") or "").strip(): port
        for port in (ports or ())
        if str(getattr(port, "key", "") or "").strip()
    }


def _find_adapter_ports(
    descriptor: GraphNodeDescriptor,
    *,
    source_kind: str,
    target_kind: str,
) -> tuple[str, str] | None:
    input_key = ""
    output_key = ""
    for port in (descriptor.inputs or ()):
        if _normalize_kind(getattr(port, "kind", "")) == str(source_kind or "").strip():
            input_key = str(getattr(port, "key", "") or "").strip()
            break
    for port in (descriptor.outputs or ()):
        if _normalize_kind(getattr(port, "kind", "")) == str(target_kind or "").strip():
            output_key = str(getattr(port, "key", "") or "").strip()
            break
    if input_key and output_key:
        return input_key, output_key
    return None


def suggest_connection_adapter_candidates(
    spec: GraphSpec,
    *,
    target_node_id: str,
    target_port_key: str,
) -> list[GraphAdapterCandidate]:
    normalized_target_node_id = str(target_node_id or "").strip()
    normalized_target_port_key = str(target_port_key or "").strip()
    if not normalized_target_node_id or not normalized_target_port_key:
        return []

    catalog = get_graph_node_catalog(graph_spec_cv_mode(spec))
    node_by_id = {
        str(getattr(node, "id", "") or "").strip(): node
        for node in (spec.nodes or [])
        if str(getattr(node, "id", "") or "").strip()
    }
    target_node = node_by_id.get(normalized_target_node_id)
    if target_node is None:
        return []
    target_descriptor = catalog.get(str(getattr(target_node, "node_type", "") or "").strip())
    target_ports = _port_map(target_node, target_descriptor, outputs=False)
    target_port = target_ports.get(normalized_target_port_key)
    if target_port is None:
        return []

    target_kind = _normalize_kind(getattr(target_port, "kind", ""))
    preferred_source_kinds = _TARGET_SOURCE_PREFERENCES.get(target_kind, ())
    if not preferred_source_kinds:
        return []

    incoming_edges = [
        edge
        for edge in (spec.edges or [])
        if bool(getattr(edge, "enabled", True))
        and str(getattr(edge, "target_node_id", "") or "").strip() == normalized_target_node_id
        and str(getattr(edge, "target_port_key", "") or "").strip() != normalized_target_port_key
    ]

    candidates: list[tuple[int, str, GraphAdapterCandidate]] = []
    for edge in incoming_edges:
        source_node = node_by_id.get(str(getattr(edge, "source_node_id", "") or "").strip())
        if source_node is None:
            continue
        source_descriptor = catalog.get(str(getattr(source_node, "node_type", "") or "").strip())
        source_ports = _port_map(source_node, source_descriptor, outputs=True)
        source_port = source_ports.get(str(getattr(edge, "source_port_key", "") or "").strip())
        if source_port is None:
            continue
        source_kind = _normalize_kind(getattr(source_port, "kind", ""))
        if source_kind not in preferred_source_kinds:
            continue

        for node_type, descriptor in catalog.items():
            if not bool(getattr(descriptor, "runtime_supported", True)):
                continue
            role = str(getattr(getattr(descriptor, "role", ""), "value", getattr(descriptor, "role", "")) or "").strip()
            if role not in {"method", "utility"}:
                continue
            adapter_ports = _find_adapter_ports(
                descriptor,
                source_kind=source_kind,
                target_kind=target_kind,
            )
            if adapter_ports is None:
                continue
            input_port_key, output_port_key = adapter_ports
            preferred = _PREFERRED_ADAPTERS.get((source_kind, target_kind), ())
            priority = 0 if node_type in preferred else 10 + preferred_source_kinds.index(source_kind)
            reason = f"Derive {target_kind} from the current {source_kind} branch before it reaches the target."
            candidate = GraphAdapterCandidate(
                node_type=str(node_type),
                title=str(getattr(descriptor, "title", "") or node_type),
                source_kind=source_kind,
                source_node_id=str(getattr(edge, "source_node_id", "") or "").strip(),
                source_port_key=str(getattr(edge, "source_port_key", "") or "").strip(),
                input_port_key=input_port_key,
                output_kind=target_kind,
                output_port_key=output_port_key,
                target_node_id=normalized_target_node_id,
                target_port_key=normalized_target_port_key,
                reason=reason,
            )
            candidates.append((priority, str(candidate.title).lower(), candidate))

    seen: set[tuple[str, str, str, str, str]] = set()
    ordered: list[GraphAdapterCandidate] = []
    for _priority, _title, candidate in sorted(candidates, key=lambda item: (item[0], item[1])):
        dedupe_key = (
            candidate.node_type,
            candidate.source_node_id,
            candidate.source_port_key,
            candidate.target_node_id,
            candidate.target_port_key,
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        ordered.append(candidate)
    return ordered
