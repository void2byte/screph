from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Dict, List

from PySide6.QtGui import QImage

from .runtime_debug import get_edge_payload_map, get_node_trace_map

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StructuredPayloadTable:
    key: str
    title: str
    kind: str
    summary: str
    columns: tuple[str, ...]
    rows: tuple[dict[str, str], ...]
    total_rows: int


def _format_simple_value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, list):
        return "[" + ", ".join(_format_simple_value(item) for item in value) + "]"
    if isinstance(value, tuple):
        return "(" + ", ".join(_format_simple_value(item) for item in value) + ")"
    return str(value)


def _format_sample_items(items: List[Dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for index, item in enumerate(items[:3], start=1):
        parts: list[str] = []
        for key in ("label", "class_name", "type", "role", "name", "id"):
            value = item.get(key)
            if value not in (None, ""):
                parts.append(f"{key}={value}")
        for key in ("text", "caption", "content", "description"):
            value = item.get(key)
            if value not in (None, ""):
                parts.append(f"{key}={value}")
        for key in ("confidence", "score"):
            value = item.get(key)
            if value is not None:
                parts.append(f"{key}={_format_simple_value(value)}")
        bbox = item.get("bbox")
        if bbox is not None:
            parts.append(f"bbox={_format_simple_value(bbox)}")
        if not parts and item:
            parts.append(", ".join(f"{key}={_format_simple_value(value)}" for key, value in item.items()))
        if parts:
            lines.append(f"  {index}. " + ", ".join(parts))
    return lines


def _append_payload_debug(lines: list[str], payload: Dict[str, Any]) -> None:
    debug = dict(payload.get("debug") or {})
    if debug.get("shape") is not None:
        lines.append(f"  shape: {debug.get('shape')}")
    if debug.get("dtype") is not None:
        lines.append(f"  dtype: {debug.get('dtype')}")
    if debug.get("coverage") is not None:
        lines.append(f"  coverage: {debug.get('coverage')}")
    if debug.get("nonzero") is not None:
        lines.append(f"  nonzero: {debug.get('nonzero')}")
    if debug.get("count") is not None:
        lines.append(f"  count: {debug.get('count')}")
    if debug.get("objects") is not None:
        lines.append(f"  objects: {debug.get('objects')}")
    if debug.get("classes") is not None:
        lines.append(f"  classes: {debug.get('classes')}")
    if debug.get("class_names_preview"):
        lines.append("  class names: " + ", ".join(str(item) for item in debug.get("class_names_preview") or []))
    if debug.get("length") is not None:
        lines.append(f"  text length: {debug.get('length')}")
    if debug.get("line_count") is not None:
        lines.append(f"  text lines: {debug.get('line_count')}")
    if debug.get("excerpt"):
        lines.append(f"  excerpt: {debug.get('excerpt')}")
    if debug.get("lines_preview"):
        lines.append("  lines:")
        lines.extend(f"    - {line}" for line in list(debug.get("lines_preview") or [])[:3])
    sample_items = list(debug.get("sample_items") or [])
    if sample_items:
        lines.append("  samples:")
        lines.extend(_format_sample_items(sample_items))
    if debug.get("point_prompt") is not None:
        lines.append(f"  point prompt: {debug.get('point_prompt')}")
    if debug.get("value") is not None:
        lines.append(f"  value: {debug.get('value')}")


def _format_payload_block(payload: Dict[str, Any], *, label_prefix: str = "-") -> list[str]:
    port_key = str(payload.get("port_key") or "").strip()
    kind = str(payload.get("kind") or "unknown").strip()
    summary = str(payload.get("summary") or "n/a").strip()
    label = port_key or kind or "payload"
    lines = [f"{label_prefix} {label} [{kind}] {summary}".rstrip()]
    _append_payload_debug(lines, payload)
    return lines


def _extract_table_from_payload(payload: Dict[str, Any], *, default_key: str) -> StructuredPayloadTable | None:
    table = payload.get("table")
    if not isinstance(table, dict):
        return None
    columns = tuple(str(item) for item in (table.get("columns") or []) if str(item))
    raw_rows = list(table.get("rows") or [])
    if not columns or not raw_rows:
        return None
    rows: list[dict[str, str]] = []
    for raw_row in raw_rows:
        if not isinstance(raw_row, dict):
            continue
        row = {column: _format_simple_value(raw_row.get(column)) for column in columns}
        rows.append(row)
    if not rows:
        return None
    try:
        total_rows = int(table.get("total_rows", len(rows)) or len(rows))
    except Exception as exc:
        logger.debug("Method-flow payload inspector: failed to normalize total_rows for payload table", exc_info=exc)
        total_rows = len(rows)
    return StructuredPayloadTable(
        key=str(payload.get("port_key") or default_key or payload.get("kind") or "payload"),
        title=str(table.get("title") or payload.get("label") or payload.get("port_key") or payload.get("kind") or "Payload"),
        kind=str(payload.get("kind") or "unknown"),
        summary=str(payload.get("summary") or "").strip(),
        columns=columns,
        rows=tuple(rows),
        total_rows=max(total_rows, len(rows)),
    )


def build_node_payload_text(panel, node_id: str) -> str:
    trace_entry = get_node_trace_map(panel).get(str(node_id or "").strip())
    if trace_entry is None:
        return (
            "No payload snapshot for this node yet.\n\n"
            "Run the advanced method flow once to inspect what this node received and returned."
        )

    input_payloads = [
        dict(item)
        for item in (trace_entry.get("input_payloads") or [])
        if isinstance(item, dict)
    ]
    output_payloads = [
        dict(item)
        for item in (trace_entry.get("output_payloads") or [])
        if isinstance(item, dict)
    ]

    lines = ["Payload details"]
    if input_payloads:
        lines.append("Inputs:")
        for payload in input_payloads:
            lines.extend(_format_payload_block(payload))
    else:
        lines.append("Inputs: none recorded")
    lines.append("")
    if output_payloads:
        lines.append("Outputs:")
        for payload in output_payloads:
            lines.extend(_format_payload_block(payload))
    else:
        lines.append("Outputs: none recorded")
    return "\n".join(lines).strip()


def build_edge_payload_text(panel, edge_id: str) -> str:
    entry = get_edge_payload_map(panel).get(str(edge_id or "").strip())
    if entry is None:
        return (
            "No payload snapshot for this connection yet.\n\n"
            "Run the advanced method flow once to inspect what crossed this edge."
        )

    lines = [
        "Payload details",
        f"Connection: {entry.get('source_node_title')}:{entry.get('source_port_key')} -> "
        f"{entry.get('target_node_title')}:{entry.get('target_port_key')}",
    ]
    lines.extend(_format_payload_block(entry, label_prefix="-"))
    return "\n".join(lines).strip()


def get_node_payload_tables(panel, node_id: str) -> list[StructuredPayloadTable]:
    trace_entry = get_node_trace_map(panel).get(str(node_id or "").strip())
    if trace_entry is None:
        return []
    tables: list[StructuredPayloadTable] = []
    for group_name, payloads in (
        ("in", trace_entry.get("input_payloads") or []),
        ("out", trace_entry.get("output_payloads") or []),
    ):
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            table = _extract_table_from_payload(
                payload,
                default_key=f"{group_name}:{payload.get('port_key') or payload.get('kind') or 'payload'}",
            )
            if table is not None:
                tables.append(table)
    return tables


def get_edge_payload_tables(panel, edge_id: str) -> list[StructuredPayloadTable]:
    entry = get_edge_payload_map(panel).get(str(edge_id or "").strip())
    if entry is None:
        return []
    table = _extract_table_from_payload(
        entry,
        default_key=f"edge:{edge_id}",
    )
    if table is None:
        return []
    return [table]


def get_node_payload_preview_qimg(panel, node_id: str) -> QImage | None:
    trace_entry = get_node_trace_map(panel).get(str(node_id or "").strip())
    if trace_entry is None:
        return None
    qimg = trace_entry.get("qimg")
    if isinstance(qimg, QImage) and not qimg.isNull():
        return qimg
    for payload in trace_entry.get("output_payloads") or []:
        if not isinstance(payload, dict):
            continue
        preview_qimg = payload.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            return preview_qimg
    for payload in trace_entry.get("input_payloads") or []:
        if not isinstance(payload, dict):
            continue
        preview_qimg = payload.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            return preview_qimg
    return None


def get_edge_payload_preview_qimg(panel, edge_id: str) -> QImage | None:
    entry = get_edge_payload_map(panel).get(str(edge_id or "").strip())
    if entry is None:
        return None
    qimg = entry.get("preview_qimg")
    if isinstance(qimg, QImage) and not qimg.isNull():
        return qimg
    return None
