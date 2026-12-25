from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Dict, List

from PySide6.QtGui import QImage
from PySide6.QtCore import QCoreApplication

from .runtime_debug import get_edge_payload_map, get_node_trace_map
from .inspection_trace import nested_run_payload_tables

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
    row_geometry: tuple[dict[str, Any], ...] = ()
    inspection_preview: dict[str, Any] = field(default_factory=dict)
    row_details: tuple[str, ...] = ()
    row_previews: tuple[QImage | None, ...] = ()
    error_rows: tuple[int, ...] = ()


@dataclass(frozen=True)
class NodePayloadPreviewPair:
    node_id: str
    input_port_key: str
    output_port_key: str
    input_summary: str
    output_summary: str
    input_qimg: QImage
    output_qimg: QImage
    same_geometry: bool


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
    if debug.get("model") is not None:
        lines.append(f"  model: {debug.get('model')}")
    if debug.get("direction") is not None:
        lines.append(f"  direction: {debug.get('direction')}")
    if debug.get("valid") is not None:
        lines.append(f"  valid: {debug.get('valid')}")
    if debug.get("matrix") is not None:
        lines.append(f"  matrix: {debug.get('matrix')}")
    if debug.get("overlap_ratio") is not None:
        lines.append(f"  overlap: {debug.get('overlap_ratio')}")
    if debug.get("residual") is not None:
        lines.append(f"  residual: {debug.get('residual')}")


def _format_payload_block(payload: Dict[str, Any], *, label_prefix: str = "-") -> list[str]:
    port_key = str(payload.get("port_key") or "").strip()
    kind = str(payload.get("kind") or "unknown").strip()
    summary = str(payload.get("summary") or "n/a").strip()
    label = port_key or kind or "payload"
    lines = [f"{label_prefix} {label} [{kind}] {summary}".rstrip()]
    _append_payload_debug(lines, payload)
    return lines


def _payload_shape(payload: Dict[str, Any]) -> tuple[int, ...]:
    debug = dict(payload.get("debug") or {})
    raw_shape = debug.get("shape")
    if not isinstance(raw_shape, (list, tuple)):
        return ()
    shape: list[int] = []
    for item in raw_shape:
        try:
            shape.append(int(item))
        except Exception as exc:
            logger.debug(
                "Method-flow payload inspector: failed to normalize payload shape item",
                exc_info=exc,
            )
            return ()
    return tuple(shape)


def _first_image_preview_payload(payloads: list[Dict[str, Any]]) -> Dict[str, Any] | None:
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        if str(payload.get("kind") or "").strip() != "image":
            continue
        if not bool(payload.get("available", False)):
            continue
        preview_qimg = payload.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            return dict(payload)
    return None


def get_node_image_payload_preview_pair(panel, node_id: str) -> NodePayloadPreviewPair | None:
    trace_entry = get_node_trace_map(panel).get(str(node_id or "").strip())
    if trace_entry is None:
        return None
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
    input_payload = _first_image_preview_payload(input_payloads)
    output_payload = _first_image_preview_payload(output_payloads)
    if input_payload is None or output_payload is None:
        return None
    input_qimg = input_payload.get("preview_qimg")
    output_qimg = output_payload.get("preview_qimg")
    if not isinstance(input_qimg, QImage) or input_qimg.isNull():
        return None
    if not isinstance(output_qimg, QImage) or output_qimg.isNull():
        return None
    input_shape = _payload_shape(input_payload)
    output_shape = _payload_shape(output_payload)
    return NodePayloadPreviewPair(
        node_id=str(node_id or "").strip(),
        input_port_key=str(input_payload.get("port_key") or ""),
        output_port_key=str(output_payload.get("port_key") or ""),
        input_summary=str(input_payload.get("summary") or ""),
        output_summary=str(output_payload.get("summary") or ""),
        input_qimg=input_qimg,
        output_qimg=output_qimg,
        same_geometry=bool(input_shape and output_shape and input_shape == output_shape),
    )


def _extract_table_from_payload(payload: Dict[str, Any], *, default_key: str) -> StructuredPayloadTable | None:
    table = payload.get("table")
    if not isinstance(table, dict):
        return None
    columns = tuple(str(item) for item in (table.get("columns") or []) if str(item))
    raw_rows = list(table.get("rows") or [])
    if not columns or not raw_rows:
        return None
    rows: list[dict[str, str]] = []
    row_indices: list[int] = []
    for raw_index, raw_row in enumerate(raw_rows):
        if not isinstance(raw_row, dict):
            continue
        row = {column: _format_simple_value(raw_row.get(column)) for column in columns}
        rows.append(row)
        row_indices.append(raw_index)
    if not rows:
        return None
    try:
        total_rows = int(table.get("total_rows", len(rows)) or len(rows))
    except Exception as exc:
        logger.debug("Method-flow payload inspector: failed to normalize total_rows for payload table", exc_info=exc)
        total_rows = len(rows)
    def aligned(key: str, default: Any) -> tuple:
        values = table.get(key)
        values = values if isinstance(values, (list, tuple)) else ()
        return tuple(values[index] if index < len(values) else default for index in row_indices)

    error_rows = table.get("error_rows")
    error_rows = error_rows if isinstance(error_rows, (list, tuple)) else ()
    return StructuredPayloadTable(
        key=str(payload.get("port_key") or default_key or payload.get("kind") or "payload"),
        title=str(table.get("title") or payload.get("label") or payload.get("port_key") or payload.get("kind") or "Payload"),
        kind=str(payload.get("kind") or "unknown"),
        summary=str(payload.get("summary") or "").strip(),
        columns=columns,
        rows=tuple(rows),
        total_rows=max(total_rows, len(rows)),
        row_geometry=tuple(dict(value) if isinstance(value, dict) else {} for value in aligned("row_geometry", {})),
        inspection_preview=dict(payload.get("inspection_preview") or {}) if isinstance(payload.get("inspection_preview"), dict) else {},
        row_details=tuple(str(value or "") for value in aligned("row_details", "")),
        row_previews=tuple(value if isinstance(value, QImage) and not value.isNull() else None for value in aligned("row_previews", None)),
        error_rows=tuple(index for index, original_index in enumerate(row_indices) if original_index in error_rows),
    )


def build_node_payload_text(panel, node_id: str) -> str:
    trace_entry = get_node_trace_map(panel).get(str(node_id or "").strip())
    if trace_entry is None:
        return (
            "No payload snapshot for this node yet.\n\n"
            "Run the processing graph once to inspect what this node received and returned."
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
    preview_pair = get_node_image_payload_preview_pair(panel, node_id)
    if preview_pair is not None:
        geometry = "same geometry" if preview_pair.same_geometry else "geometry differs or unknown"
        lines.append("Image input/output preview:")
        lines.append(
            f"- input {preview_pair.input_port_key}: {preview_pair.input_summary}"
        )
        lines.append(
            f"- output {preview_pair.output_port_key}: {preview_pair.output_summary}"
        )
        lines.append(f"- {geometry}")
        lines.append("")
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
    nested_runs = trace_entry.get("nested_runs")
    if isinstance(nested_runs, list) and nested_runs:
        lines.append("")
        lines.append(QCoreApplication.translate("CVGraphInspectionTrace", "Записанные вложенные запуски: {count}. Выберите запуск в переключателе таблиц; просмотр не запускает обработку.").format(count=len(nested_runs)))
        omitted = trace_entry.get("nested_runs_omitted", 0)
        if omitted:
            lines.append(QCoreApplication.translate("CVGraphInspectionTrace", "Не показано запусков: {count}").format(count=omitted))
    return "\n".join(lines).strip()


def build_edge_payload_text(panel, edge_id: str) -> str:
    entry = get_edge_payload_map(panel).get(str(edge_id or "").strip())
    if entry is None:
        return (
            "No payload snapshot for this connection yet.\n\n"
            "Run the processing graph once to inspect what crossed this edge."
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
    for payload in nested_run_payload_tables(trace_entry):
        table = _extract_table_from_payload(payload, default_key="nested")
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
    for payload in (() if "output_payloads" in trace_entry else trace_entry.get("input_payloads") or []):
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
