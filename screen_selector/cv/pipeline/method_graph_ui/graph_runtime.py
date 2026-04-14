from __future__ import annotations

from dataclasses import dataclass, field
import logging
import cv2
import numpy as np
import time
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtGui import QImage

from ...methods.core.registry import get_method_by_step_type
from ...methods.core.types import CVDataKind, CVExecutionContext, CVExecutionMode, CVFrame
from ..engine import (
    _finalize_pipeline_frame,
    _get_effective_img,
    _numpy_image_to_qimage,
    _output_mode_preview_qimage,
)
from ..registry import merge_params_with_defaults
from .catalog import get_graph_node_catalog
from .compiler import compile_graph_spec
from .models import GraphEdgeSpec, GraphNodeRole, GraphNodeSpec, GraphSpec
from .runtime_state import apply_runtime_state


logger = logging.getLogger(__name__)


@dataclass
class MethodFlowRuntimeSupport:
    compatible: bool = True
    executable: bool = True
    requires_point_prompt: bool = False
    has_point_prompt: bool = False
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ordered_node_ids: List[str] = field(default_factory=list)
    ordered_method_node_ids: List[str] = field(default_factory=list)


def _node_role(node: GraphNodeSpec) -> str:
    return str(getattr(node.role, "value", node.role) or "")


def _enabled_nodes(spec: GraphSpec) -> Dict[str, GraphNodeSpec]:
    return {
        str(node.id or ""): node
        for node in (spec.nodes or [])
        if bool(getattr(node, "enabled", True)) and str(getattr(node, "id", "") or "").strip()
    }


def _enabled_edges(spec: GraphSpec) -> List[GraphEdgeSpec]:
    return [
        edge
        for edge in (spec.edges or [])
        if bool(getattr(edge, "enabled", True))
    ]


def analyze_method_flow_runtime(
    spec: GraphSpec,
    *,
    frame: Optional[CVFrame] = None,
) -> MethodFlowRuntimeSupport:
    point_prompt = frame.get_point_prompt() if frame is not None else None
    plan = compile_graph_spec(spec)
    support = MethodFlowRuntimeSupport(
        compatible=bool(plan.compatible),
        executable=bool(plan.compatible),
        has_point_prompt=point_prompt is not None,
        issues=list(plan.issues or []),
        warnings=list(plan.warnings or []),
        ordered_node_ids=list(plan.ordered_node_ids or []),
        ordered_method_node_ids=list(plan.ordered_method_node_ids or []),
    )
    if not plan.compatible:
        support.executable = False
        return support

    catalog = get_graph_node_catalog()
    nodes_by_id = _enabled_nodes(spec)
    outgoing_edges: Dict[str, List[GraphEdgeSpec]] = {node_id: [] for node_id in nodes_by_id}
    incoming_edges: Dict[str, List[GraphEdgeSpec]] = {node_id: [] for node_id in nodes_by_id}
    for edge in _enabled_edges(spec):
        outgoing_edges.setdefault(str(edge.source_node_id or ""), []).append(edge)
        incoming_edges.setdefault(str(edge.target_node_id or ""), []).append(edge)

    source_image_nodes = [
        node for node in nodes_by_id.values() if str(node.node_type or "") == "source_image"
    ]
    if not source_image_nodes:
        support.issues.append("Method-flow runtime requires a source_image node.")

    result_output_nodes = [
        node for node in nodes_by_id.values() if str(node.node_type or "") == "result_output"
    ]
    method_nodes = [
        node
        for node in nodes_by_id.values()
        if _node_role(node) == GraphNodeRole.METHOD.value
    ]
    if not method_nodes:
        support.issues.append("Method flow has no executable CV method nodes.")

    for node in nodes_by_id.values():
        descriptor = catalog.get(str(node.node_type or ""))
        if descriptor is None:
            support.issues.append(f'Unknown method-flow node type: "{node.node_type}".')
            continue
        if not bool(getattr(descriptor, "runtime_supported", True)):
            support.issues.append(
                f'{node.title}: {str(getattr(descriptor, "runtime_note", "") or "Node is not executable in method-flow runtime.")}'
            )
        if str(node.node_type or "") == "source_point_prompt":
            if outgoing_edges.get(node.id):
                support.requires_point_prompt = True
                if point_prompt is None:
                    message = (
                        "Method flow uses source_point_prompt and requires a click/point prompt at runtime."
                    )
                    if frame is None:
                        support.warnings.append(message)
                    else:
                        support.issues.append(message)

    if not result_output_nodes:
        leaf_method_nodes = []
        for node in method_nodes:
            has_downstream = any(
                str(edge.source_node_id or "") == str(node.id or "")
                and bool(getattr(edge, "enabled", True))
                for edge in _enabled_edges(spec)
            )
            if not has_downstream:
                leaf_method_nodes.append(node)
        if len(leaf_method_nodes) > 1:
            support.issues.append(
                "Method flow has multiple terminal branches. Add a result_output node to make the runtime target explicit."
            )

    for node in method_nodes:
        method = get_method_by_step_type(node.node_type)
        if method is None:
            support.issues.append(f'No CV method is registered for step "{node.node_type}".')
            continue
        descriptor = method.get_descriptor()
        if bool(getattr(descriptor, "terminal_in_pipeline", False)):
            downstream_method_edges = [
                edge
                for edge in outgoing_edges.get(node.id, [])
                if (
                    str(edge.target_node_id or "") in nodes_by_id
                    and _node_role(nodes_by_id[str(edge.target_node_id or "")]) == GraphNodeRole.METHOD.value
                )
            ]
            if downstream_method_edges:
                support.issues.append(
                    f'{node.title}: terminal method cannot feed downstream method nodes.'
                )

    if support.issues:
        support.executable = False
    return support


def _get_port_value_from_frame(frame: CVFrame, kind: str) -> Any:
    normalized = str(kind or "").strip()
    if normalized == "image":
        return frame.working_image
    if normalized == "mask":
        return frame.mask
    if normalized == "contours":
        return frame.contours
    if normalized == "detections":
        return frame.detections
    if normalized == "elements":
        return frame.elements
    if normalized == "text":
        return frame.text
    if normalized == "preview":
        return frame.preview_qimg
    if normalized == "point_prompt":
        return frame.get_point_prompt()
    return None


def _build_input_maps(spec: GraphSpec) -> tuple[Dict[str, List[GraphEdgeSpec]], Dict[str, List[GraphEdgeSpec]]]:
    incoming: Dict[str, List[GraphEdgeSpec]] = {}
    outgoing: Dict[str, List[GraphEdgeSpec]] = {}
    for edge in _enabled_edges(spec):
        incoming.setdefault(str(edge.target_node_id or ""), []).append(edge)
        outgoing.setdefault(str(edge.source_node_id or ""), []).append(edge)
    return incoming, outgoing


def _resolve_node_inputs(
    node: GraphNodeSpec,
    incoming_edges: Dict[str, List[GraphEdgeSpec]],
    node_outputs: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for edge in incoming_edges.get(str(node.id or ""), []):
        source_map = node_outputs.get(str(edge.source_node_id or ""), {})
        if str(edge.source_port_key or "") in source_map:
            values[str(edge.target_port_key or "")] = source_map.get(str(edge.source_port_key or ""))
    return values


def _build_method_frame(
    base_frame: CVFrame,
    node: GraphNodeSpec,
    input_values: Dict[str, Any],
) -> CVFrame:
    image_value = input_values.get("image")
    if image_value is None:
        image_value, _img_in_kind, _mask_cov = _get_effective_img(base_frame)
    frame = CVFrame(
        image=image_value,
        base_image=base_frame.base_image if base_frame.base_image is not None else image_value,
        mask=input_values.get("mask"),
        contours=input_values.get("contours"),
        detections=input_values.get("detections"),
        elements=input_values.get("elements"),
        text=input_values.get("text"),
        preview_qimg=input_values.get("preview"),
        metrics={},
        data={},
        artifacts={},
        prompt=dict(base_frame.prompt or {}),
    )
    point_prompt = input_values.get("point")
    if point_prompt is not None:
        frame.prompt["point"] = point_prompt
    if frame.base_image is None:
        frame.base_image = base_frame.base_image
    return frame


def _payload_has_visible_result(payload: Dict[str, Any] | None) -> bool:
    if not isinstance(payload, dict):
        return False
    return any(
        (
            payload.get("image") is not None,
            payload.get("mask") is not None,
            payload.get("contours") is not None,
            payload.get("detections") is not None,
            payload.get("elements") is not None,
            payload.get("text") not in (None, ""),
            payload.get("preview") is not None,
        )
    )


def _build_preview_from_payload(payload: Dict[str, Any]) -> Optional[QImage]:
    preview = payload.get("preview")
    if isinstance(preview, QImage) and not preview.isNull():
        return preview
    image_value = payload.get("image")
    mask_value = payload.get("mask")
    return _output_mode_preview_qimage(image_value, mask_value, "auto")


def _build_contours_preview_qimage(
    contours: Any,
    *,
    reference_image: Any = None,
) -> Optional[QImage]:
    if contours is None:
        return None
    shape = getattr(reference_image, "shape", None)
    if not isinstance(shape, tuple) or len(shape) < 2:
        return None
    try:
        height = int(shape[0])
        width = int(shape[1])
    except Exception as exc:
        logger.debug("Graph runtime: failed to read contour preview reference shape: %s", exc)
        return None
    if height <= 0 or width <= 0:
        return None
    try:
        contour_list = [
            np.asarray(contour)
            for contour in (contours or [])
            if contour is not None and len(contour) > 0
        ]
    except Exception as exc:
        logger.debug("Graph runtime: failed to normalize contours for preview: %s", exc)
        return None
    if not contour_list:
        return None
    try:
        preview_mask = np.zeros((height, width), dtype=np.uint8)
        cv2.drawContours(preview_mask, contour_list, -1, 255, 1)
    except Exception as exc:
        logger.debug("Graph runtime: failed to draw contour preview mask: %s", exc)
        return None
    return _output_mode_preview_qimage(None, preview_mask, "binary")


def _trim_payload_text(value: Any, limit: int = 120) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) <= limit:
        return text
    return text[: max(limit - 3, 0)].rstrip() + "..."


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except Exception as exc:
        logger.debug("Graph runtime: failed to coerce int value=%r: %s", value, exc)
        return None


def _normalize_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        return None
    bbox: list[float] = []
    for item in value[:4]:
        try:
            bbox.append(round(float(item), 2))
        except Exception as exc:
            logger.debug("Graph runtime: failed to normalize bbox item=%r: %s", item, exc)
            return None
    return bbox


def _build_sample_items(items: list[Any], *, limit: int = 3) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for item in items[: max(limit, 0)]:
        if not isinstance(item, dict):
            samples.append({"value": _trim_payload_text(item, 80)})
            continue
        sample: dict[str, Any] = {}
        for key in ("label", "class_name", "type", "role", "name", "id"):
            value = item.get(key)
            if value not in (None, ""):
                sample[key] = value
                break
        for key in ("text", "caption", "content", "description"):
            value = item.get(key)
            if value not in (None, ""):
                sample[key] = _trim_payload_text(value, 80)
                break
        for key in ("confidence", "score"):
            if key in item and item.get(key) is not None:
                try:
                    sample[key] = round(float(item.get(key)), 4)
                except Exception as exc:
                    logger.debug(
                        "Graph runtime: failed to normalize confidence key=%s value=%r: %s",
                        key,
                        item.get(key),
                        exc,
                    )
                    sample[key] = item.get(key)
                break
        bbox = _normalize_bbox(item.get("bbox"))
        if bbox is not None:
            sample["bbox"] = bbox
        if not sample:
            sample["keys"] = sorted(str(key) for key in item.keys())[:6]
        samples.append(sample)
    return samples


def _table_row_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_table_row_value(item) for item in value) + "]"
    return str(value)


def _build_payload_table(kind: str, value: Any) -> dict[str, Any] | None:
    normalized_kind = str(kind or "").strip()
    if value is None:
        return None

    if normalized_kind == "text":
        text = str(value or "")
        lines = text.splitlines() or ([text] if text else [])
        rows = [
            {"line": str(index), "text": _trim_payload_text(line, 240)}
            for index, line in enumerate(lines[:200], start=1)
        ]
        return {
            "title": "Text Lines",
            "columns": ["line", "text"],
            "rows": rows,
            "total_rows": len(lines),
        }

    if normalized_kind == "elements":
        if isinstance(value, dict) and isinstance(value.get("elements"), list):
            value = value.get("elements")
        if isinstance(value, list):
            rows: list[dict[str, str]] = []
            for item in value[:200]:
                if not isinstance(item, dict):
                    rows.append({"value": _trim_payload_text(item, 180)})
                    continue
                row: dict[str, str] = {
                    "label": _table_row_value(
                        item.get("label")
                        or item.get("class_name")
                        or item.get("type")
                        or item.get("role")
                        or item.get("name")
                    ),
                    "text": _trim_payload_text(
                        item.get("text")
                        or item.get("caption")
                        or item.get("content")
                        or item.get("description"),
                        180,
                    ),
                    "confidence": _table_row_value(item.get("confidence") or item.get("score")),
                    "bbox": _table_row_value(_normalize_bbox(item.get("bbox"))),
                }
                rows.append(row)
            return {
                "title": "Elements",
                "columns": ["label", "text", "confidence", "bbox"],
                "rows": rows,
                "total_rows": len(value),
            }
        return None

    if normalized_kind == "detections":
        if isinstance(value, dict):
            class_names = [
                str(item).strip()
                for item in (value.get("class_names") or [])
                if str(item).strip()
            ]
            return {
                "title": "Detections",
                "columns": ["objects", "classes", "class_names"],
                "rows": [
                    {
                        "objects": _table_row_value(_to_int(value.get("objects"))),
                        "classes": _table_row_value(_to_int(value.get("classes"))),
                        "class_names": ", ".join(class_names),
                    }
                ],
                "total_rows": 1,
            }
        if isinstance(value, (list, tuple)):
            rows: list[dict[str, str]] = []
            for item in list(value)[:200]:
                if not isinstance(item, dict):
                    rows.append({"value": _trim_payload_text(item, 180)})
                    continue
                row: dict[str, str] = {
                    "label": _table_row_value(
                        item.get("label") or item.get("class_name") or item.get("name")
                    ),
                    "confidence": _table_row_value(item.get("confidence") or item.get("score")),
                    "bbox": _table_row_value(_normalize_bbox(item.get("bbox"))),
                }
                rows.append(row)
            return {
                "title": "Detections",
                "columns": ["label", "confidence", "bbox"],
                "rows": rows,
                "total_rows": len(value),
            }
        return None
    return None


def _describe_payload(kind: str, value: Any) -> dict[str, Any]:
    normalized_kind = str(kind or "").strip()
    debug: dict[str, Any] = {"kind": normalized_kind}
    summary = f"{normalized_kind}: empty"
    preview_qimg: Optional[QImage] = None
    table: dict[str, Any] | None = None

    if value is None:
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}

    if normalized_kind == "image":
        if isinstance(value, np.ndarray):
            shape = tuple(int(dim) for dim in value.shape)
            debug.update(
                {
                    "shape": shape,
                    "dtype": str(value.dtype),
                }
            )
            summary = f"image {shape} {value.dtype}"
            preview_qimg = _numpy_image_to_qimage(value)
        else:
            summary = f"image payload type {type(value).__name__}"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": preview_qimg, "debug": debug, "table": None}

    if normalized_kind == "mask":
        try:
            array = np.asarray(value)
            shape = tuple(int(dim) for dim in array.shape)
            coverage = float((array > 0).mean()) if array.size else 0.0
            nonzero = int(np.count_nonzero(array))
            debug.update(
                {
                    "shape": shape,
                    "dtype": str(array.dtype),
                    "coverage": round(coverage, 4),
                    "nonzero": nonzero,
                }
            )
            summary = f"mask {shape} {array.dtype} cov={coverage:.4f} nonzero={nonzero}"
            preview_qimg = _output_mode_preview_qimage(None, array, "binary")
        except Exception as exc:
            logger.debug("Graph runtime: failed to describe mask payload type=%s: %s", type(value).__name__, exc)
            summary = f"mask payload type {type(value).__name__}"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": preview_qimg, "debug": debug, "table": None}

    if normalized_kind == "contours":
        try:
            count = len(value)
        except Exception as exc:
            logger.debug("Graph runtime: failed to count contours payload: %s", exc)
            count = None
        debug["count"] = count
        summary = f"contours count={count}" if count is not None else "contours payload"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}

    if normalized_kind == "detections":
        table = _build_payload_table(normalized_kind, value)
        if isinstance(value, dict):
            objects = _to_int(value.get("objects"))
            classes = _to_int(value.get("classes"))
            class_names = [
                str(item).strip()
                for item in (value.get("class_names") or [])
                if str(item).strip()
            ]
            if objects is not None:
                debug["objects"] = objects
            if classes is not None:
                debug["classes"] = classes
            if class_names:
                debug["class_names"] = class_names[:8]
                debug["class_names_preview"] = class_names[:4]
            summary_parts = ["detections"]
            if objects is not None:
                summary_parts.append(f"objects={objects}")
            if classes is not None:
                summary_parts.append(f"classes={classes}")
            if class_names:
                summary_parts.append(f"labels={', '.join(class_names[:3])}")
            summary = " ".join(summary_parts)
            return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}
        if isinstance(value, (list, tuple)):
            count = len(value)
            debug["count"] = count
            debug["sample_items"] = _build_sample_items(list(value))
            summary = f"detections count={count}"
            return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}
        try:
            debug["count"] = len(value)
            summary = f"detections count={len(value)}"
        except Exception as exc:
            logger.debug("Graph runtime: failed to count detections payload: %s", exc)
            summary = "detections payload"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}

    if normalized_kind == "elements":
        table = _build_payload_table(normalized_kind, value)
        if isinstance(value, dict) and isinstance(value.get("elements"), list):
            value = value.get("elements")
        if isinstance(value, list):
            count = len(value)
            debug["count"] = count
            debug["sample_items"] = _build_sample_items(value)
            summary = f"elements count={count}"
            return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}
        try:
            count = len(value)
        except Exception as exc:
            logger.debug("Graph runtime: failed to count elements payload: %s", exc)
            count = None
        debug["count"] = count
        summary = f"elements count={count}" if count is not None else "elements payload"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}

    if normalized_kind == "text":
        table = _build_payload_table(normalized_kind, value)
        text = str(value or "")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        excerpt = _trim_payload_text(text, 140)
        debug["length"] = len(text)
        debug["line_count"] = len(lines)
        if excerpt:
            debug["excerpt"] = excerpt
        if lines:
            debug["lines_preview"] = [_trim_payload_text(line, 100) for line in lines[:3]]
        summary = f"text length={len(text)} lines={len(lines)}"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}

    if normalized_kind == "point_prompt":
        point = getattr(value, "as_tuple", None)
        if callable(point):
            point = point()
        elif isinstance(value, (tuple, list)) and len(value) >= 2:
            point = (int(value[0]), int(value[1]))
        else:
            point = None
        debug["point_prompt"] = point
        summary = f"point prompt {point}" if point is not None else "point prompt payload"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}

    if normalized_kind == "bool":
        bool_value = bool(value)
        debug["value"] = bool_value
        summary = f"bool {bool_value}"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}

    if isinstance(value, (list, tuple, dict, set)):
        try:
            debug["count"] = len(value)
            summary = f"{normalized_kind or type(value).__name__} count={len(value)}"
        except Exception as exc:
            logger.debug("Graph runtime: failed to count generic payload kind=%s: %s", normalized_kind, exc)
            summary = f"{normalized_kind or type(value).__name__} payload"
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}

    summary = f"{normalized_kind or type(value).__name__} payload type {type(value).__name__}"
    return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": None}


def _build_port_payloads(ports, values: Dict[str, Any]) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for port in (ports or ()):
        port_key = str(getattr(port, "key", "") or "")
        port_kind = str(getattr(port, "kind", "") or "")
        value = values.get(port_key)
        payload = _describe_payload(port_kind, value)
        payloads.append(
            {
                "port_key": port_key,
                "label": str(getattr(port, "label", "") or port_key),
                "kind": payload.get("kind") or port_kind,
                "optional": bool(getattr(port, "optional", False)),
                "available": value is not None,
                "summary": str(payload.get("summary") or ""),
                "preview_qimg": payload.get("preview_qimg"),
                "debug": dict(payload.get("debug") or {}),
                "table": dict(payload.get("table") or {}) if isinstance(payload.get("table"), dict) else None,
            }
        )
    return payloads


def _resolve_edge_kind(edge: GraphEdgeSpec, nodes_by_id: Dict[str, GraphNodeSpec]) -> str:
    source_node = nodes_by_id.get(str(edge.source_node_id or ""))
    if source_node is not None:
        for port in (source_node.outputs or ()):
            if str(getattr(port, "key", "") or "") == str(edge.source_port_key or ""):
                return str(getattr(port, "kind", "") or "")
    target_node = nodes_by_id.get(str(edge.target_node_id or ""))
    if target_node is not None:
        for port in (target_node.inputs or ()):
            if str(getattr(port, "key", "") or "") == str(edge.target_port_key or ""):
                return str(getattr(port, "kind", "") or "")
    return ""


def _build_edge_payload_entry(
    edge: GraphEdgeSpec,
    *,
    nodes_by_id: Dict[str, GraphNodeSpec],
    value: Any,
) -> dict[str, Any]:
    kind = _resolve_edge_kind(edge, nodes_by_id)
    payload = _describe_payload(kind, value)
    source_node = nodes_by_id.get(str(edge.source_node_id or ""))
    target_node = nodes_by_id.get(str(edge.target_node_id or ""))
    entry = {
        "id": str(edge.id or ""),
        "source_node_id": str(edge.source_node_id or ""),
        "source_node_title": str(getattr(source_node, "title", edge.source_node_id) or edge.source_node_id or ""),
        "source_port_key": str(edge.source_port_key or ""),
        "target_node_id": str(edge.target_node_id or ""),
        "target_node_title": str(getattr(target_node, "title", edge.target_node_id) or edge.target_node_id or ""),
        "target_port_key": str(edge.target_port_key or ""),
        "kind": payload.get("kind") or kind,
        "summary": str(payload.get("summary") or ""),
        "preview_qimg": payload.get("preview_qimg"),
        "debug": dict(payload.get("debug") or {}),
        "table": dict(payload.get("table") or {}) if isinstance(payload.get("table"), dict) else None,
    }
    return apply_runtime_state(
        entry,
        state="carried" if value is not None else "missing",
        active=value is not None,
        reason="Payload is empty." if value is None else "",
    )


def _ensure_edge_payload_entry(
    edge_payloads: Dict[str, dict[str, Any]],
    edge: GraphEdgeSpec,
    *,
    nodes_by_id: Dict[str, GraphNodeSpec],
    node_outputs: Dict[str, Dict[str, Any]],
) -> dict[str, Any]:
    edge_id = str(edge.id or "")
    existing = edge_payloads.get(edge_id)
    if existing is not None:
        return existing
    source_map = node_outputs.get(str(edge.source_node_id or ""), {})
    value = source_map.get(str(edge.source_port_key or ""))
    entry = _build_edge_payload_entry(
        edge,
        nodes_by_id=nodes_by_id,
        value=value,
    )
    edge_payloads[edge_id] = entry
    return entry


def _set_edge_state(
    edge_payloads: Dict[str, dict[str, Any]],
    edge: GraphEdgeSpec,
    *,
    nodes_by_id: Dict[str, GraphNodeSpec],
    node_outputs: Dict[str, Dict[str, Any]],
    state: str,
    active: bool | None = None,
    branch: str = "",
    reason: str = "",
) -> None:
    entry = _ensure_edge_payload_entry(
        edge_payloads,
        edge,
        nodes_by_id=nodes_by_id,
        node_outputs=node_outputs,
    )
    edge_payloads[str(edge.id or "")] = apply_runtime_state(
        entry,
        state=state,
        active=active,
        branch=branch,
        reason=reason,
    )


def _coerce_condition(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _clone_runtime_value(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.copy()
    return value


def _merge_mask_values(mask_a: Any, mask_b: Any) -> tuple[Any, str | None]:
    if mask_a is None:
        return _clone_runtime_value(mask_b), None
    if mask_b is None:
        return _clone_runtime_value(mask_a), None
    try:
        array_a = np.asarray(mask_a)
        array_b = np.asarray(mask_b)
        if array_a.shape != array_b.shape:
            return _clone_runtime_value(mask_a), "mask branches have different shapes; branch A was kept."
        merged = np.maximum(array_a, array_b)
        if isinstance(mask_a, np.ndarray):
            merged = merged.astype(mask_a.dtype, copy=False)
        return merged, None
    except Exception as exc:
        return _clone_runtime_value(mask_a), f"mask branches could not be merged cleanly: {exc}"


def _merge_image_values(image_a: Any, image_b: Any) -> tuple[Any, str | None]:
    if image_a is None:
        return _clone_runtime_value(image_b), None
    if image_b is None:
        return _clone_runtime_value(image_a), None
    try:
        array_a = np.asarray(image_a)
        array_b = np.asarray(image_b)
        if array_a.shape != array_b.shape:
            return _clone_runtime_value(image_a), "image branches have different shapes; branch A was kept."
        if not np.issubdtype(array_a.dtype, np.number) or not np.issubdtype(array_b.dtype, np.number):
            return _clone_runtime_value(image_a), "image branches are not numeric arrays; branch A was kept."

        merged = (array_a.astype(np.float32) + array_b.astype(np.float32)) / 2.0
        if np.issubdtype(array_a.dtype, np.integer):
            info = np.iinfo(array_a.dtype)
            merged = np.clip(np.rint(merged), info.min, info.max).astype(array_a.dtype)
        else:
            merged = merged.astype(array_a.dtype, copy=False)
        return merged, None
    except Exception as exc:
        return _clone_runtime_value(image_a), f"image branches could not be merged cleanly: {exc}"


def _resolve_method_execution_mode(method, step_frame: CVFrame) -> CVExecutionMode:
    descriptor = method.get_descriptor()
    if (
        bool(getattr(descriptor, "supports_point_prompt", False))
        and bool(descriptor.accepts(CVDataKind.POINT_PROMPT))
        and step_frame.get_point_prompt() is not None
    ):
        return CVExecutionMode.POINT_PROMPT
    return CVExecutionMode.PIPELINE


def _node_io_signature(node: GraphNodeSpec) -> str:
    inputs = ", ".join(str(getattr(port, "key", "") or "") for port in (node.inputs or ())) or "none"
    outputs = ", ".join(str(getattr(port, "key", "") or "") for port in (node.outputs or ())) or "none"
    return f"{inputs} -> {outputs}"


def _append_runtime_trace(
    trace: list[dict[str, Any]],
    node: GraphNodeSpec,
    *,
    trace_role: str,
    family: str = "",
    io: str = "",
    exec_mode: str = "",
    ms: float | None = None,
    mask_cov: float | None = None,
    qimg: QImage | None = None,
    runtime_summary: str = "",
    runtime_badge: str = "",
    warnings: list[str] | None = None,
    debug: dict[str, Any] | None = None,
    input_payloads: list[dict[str, Any]] | None = None,
    output_payloads: list[dict[str, Any]] | None = None,
    runtime_state: str = "",
    state_reason: str = "",
) -> None:
    trace.append(
        {
            "idx": len(trace) + 1,
            "id": str(node.id or ""),
            "title": str(node.title or node.node_type or ""),
            "type": str(node.node_type or ""),
            "family": family,
            "io": io or _node_io_signature(node),
            "trace_role": str(trace_role or ""),
            "exec_mode": str(exec_mode or ""),
            "ms": round(float(ms), 2) if ms is not None else None,
            "mask_cov": round(float(mask_cov), 4) if mask_cov is not None else None,
            "compat_warnings": [],
            "compat_adapters": [],
            "compat_notes": [],
            "runtime_summary": str(runtime_summary or ""),
            "runtime_badge": str(runtime_badge or ""),
            "warnings": list(warnings or []),
            "debug": dict(debug or {}),
            "input_payloads": list(input_payloads or []),
            "output_payloads": list(output_payloads or []),
            "runtime_state": str(runtime_state or ""),
            "state_reason": str(state_reason or ""),
            "qimg": qimg,
        }
    )


def run_method_flow_on_frame(
    frame: CVFrame,
    spec: GraphSpec,
    *,
    panel=None,
) -> CVFrame:
    result_frame, _trace = run_method_flow_on_frame_traced(frame, spec, panel=panel)
    return result_frame


def run_method_flow_on_frame_traced(
    frame: CVFrame,
    spec: GraphSpec,
    *,
    panel=None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    # Keep the public runtime entrypoint stable while the execution engine lives
    # in a dedicated module. This keeps graph runtime/UI contracts intact and
    # makes it easier to evolve lazy branching separately from the payload/debug layer.
    from .lazy_runtime import run_lazy_method_flow_on_frame_traced

    return run_lazy_method_flow_on_frame_traced(frame, spec, panel=panel)
