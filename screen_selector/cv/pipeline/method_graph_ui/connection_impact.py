from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .edit_ops import connect_graph_nodes, reconnect_graph_edge
from .models import GraphSpec, deserialize_graph_spec, serialize_graph_spec
from .validation import analyze_graph_spec


@dataclass(frozen=True)
class GraphConnectionImpact:
    ok: bool
    message: str = ""
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    affected_node_ids: tuple[str, ...] = ()

    @property
    def has_semantic_changes(self) -> bool:
        return bool(self.warnings or self.notes)


def _clone_spec(spec: GraphSpec) -> GraphSpec:
    return deserialize_graph_spec(serialize_graph_spec(spec))


def _append_unique(messages: list[str], message: str) -> None:
    normalized = str(message or "").strip()
    if normalized and normalized not in messages:
        messages.append(normalized)


def _node_message_set(values: Iterable[str]) -> set[str]:
    return {
        str(item or "").strip()
        for item in (values or ())
        if str(item or "").strip()
    }


def _collect_report_delta(before_report, after_report) -> GraphConnectionImpact:
    warning_lines: list[str] = []
    note_lines: list[str] = []
    affected_node_ids: list[str] = []

    before_graph_warnings = _node_message_set(getattr(before_report, "warnings", ()))
    after_graph_warnings = _node_message_set(getattr(after_report, "warnings", ()))
    for message in sorted(after_graph_warnings - before_graph_warnings):
        _append_unique(warning_lines, f"Graph: {message}")

    before_graph_notes = _node_message_set(getattr(before_report, "notes", ()))
    after_graph_notes = _node_message_set(getattr(after_report, "notes", ()))
    for message in sorted(after_graph_notes - before_graph_notes):
        _append_unique(note_lines, f"Graph: {message}")

    before_nodes = dict(getattr(before_report, "node_reports", {}) or {})
    after_nodes = dict(getattr(after_report, "node_reports", {}) or {})

    for node_id, after_node in after_nodes.items():
        before_node = before_nodes.get(node_id)
        title = str(
            getattr(after_node, "title", "")
            or getattr(after_node, "node_type", "")
            or str(node_id or "")
        ).strip()
        node_warning_delta = _node_message_set(getattr(after_node, "warnings", ())) - _node_message_set(
            getattr(before_node, "warnings", ()) if before_node is not None else ()
        )
        node_note_delta = _node_message_set(getattr(after_node, "notes", ())) - _node_message_set(
            getattr(before_node, "notes", ()) if before_node is not None else ()
        )
        if node_warning_delta or node_note_delta:
            affected_node_ids.append(str(node_id or "").strip())
        for message in sorted(node_warning_delta):
            _append_unique(warning_lines, f"{title}: {message}")
        for message in sorted(node_note_delta):
            _append_unique(note_lines, f"{title}: {message}")

    return GraphConnectionImpact(
        ok=True,
        warnings=tuple(warning_lines),
        notes=tuple(note_lines),
        affected_node_ids=tuple(
            item for item in affected_node_ids if str(item or "").strip()
        ),
    )


def preview_graph_connection_impact(
    spec: GraphSpec,
    *,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> GraphConnectionImpact:
    before_report = analyze_graph_spec(spec)
    simulated = _clone_spec(spec)
    result = connect_graph_nodes(
        simulated,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not result.ok:
        return GraphConnectionImpact(ok=False, message=str(result.message or "").strip())
    after_report = analyze_graph_spec(simulated)
    delta = _collect_report_delta(before_report, after_report)
    return GraphConnectionImpact(
        ok=True,
        message=str(result.message or "").strip(),
        warnings=delta.warnings,
        notes=delta.notes,
        affected_node_ids=delta.affected_node_ids,
    )


def preview_graph_reconnect_impact(
    spec: GraphSpec,
    edge_id: str,
    *,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> GraphConnectionImpact:
    before_report = analyze_graph_spec(spec)
    simulated = _clone_spec(spec)
    result = reconnect_graph_edge(
        simulated,
        edge_id,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not result.ok:
        return GraphConnectionImpact(ok=False, message=str(result.message or "").strip())
    after_report = analyze_graph_spec(simulated)
    delta = _collect_report_delta(before_report, after_report)
    return GraphConnectionImpact(
        ok=True,
        message=str(result.message or "").strip(),
        warnings=delta.warnings,
        notes=delta.notes,
        affected_node_ids=delta.affected_node_ids,
    )
