from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import numpy as np
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtGui import QImage
from PySide6.QtCore import QCoreApplication

from ...methods.core.spatial import (
    FRAME_SOURCE_IDENTITY_DATA_KEY,
    ensure_spatial_state,
    normalize_source_identity,
)
from ...methods.core.types import CVDataKind, CVExecutionMode, CVFrame
from ...utils.contour_preview import build_contour_measurements, build_contours_preview_qimage
from ..engine import (
    _get_effective_img,
    _numpy_image_to_qimage,
    _output_mode_preview_qimage,
)
from .compiler import CompiledGraphPlan, compile_graph_spec
from .execution_scope import collect_dependency_ids
from .models import (
    GraphEdgeSpec,
    GraphNodeRole,
    GraphNodeSpec,
    GraphSpec,
)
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


def analyze_method_flow_runtime(
    spec: GraphSpec,
    *,
    frame: Optional[CVFrame] = None,
) -> MethodFlowRuntimeSupport:
    return _analyze_method_flow_runtime_with_plan(
        spec,
        compile_graph_spec(spec),
        frame=frame,
    )


def _analyze_method_flow_runtime_with_plan(
    _spec: GraphSpec,
    plan: CompiledGraphPlan,
    *,
    frame: Optional[CVFrame] = None,
) -> MethodFlowRuntimeSupport:
    point_prompt = frame.get_point_prompt() if frame is not None else None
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

    required_ids = collect_dependency_ids(
        (plan.output_binding.result_node_id, plan.output_binding.preview_node_id),
        plan.edges,
    )
    nodes_by_id = {
        str(node.node_id or ""): node
        for node in plan.nodes
        if node.node_id in required_ids
    }
    outgoing_edges = {
        node_id: []
        for node_id in nodes_by_id
    }
    for edge in plan.edges:
        if edge.target_node_id not in required_ids:
            continue
        outgoing_edges.setdefault(
            str(edge.source_node_id or ""),
            [],
        ).append(edge)

    source_image_nodes = [
        node for node in nodes_by_id.values() if str(node.node_type or "") in {"source_image", "graph_input"}
    ]
    if not source_image_nodes:
        support.issues.append("Processing-graph runtime requires a source_image node.")

    result_output_nodes = [
        node for node in nodes_by_id.values() if str(node.node_type or "") == "result_output"
    ]
    for node in nodes_by_id.values():
        if not bool(node.runtime_supported):
            support.issues.append(
                f'{node.title}: {str(node.runtime_note or "Node is not executable in processing-graph runtime.")}'
            )
        if str(node.node_type or "") == "source_point_prompt":
            if outgoing_edges.get(node.node_id):
                support.requires_point_prompt = True
                if point_prompt is None:
                    message = (
                        "Processing graph uses source_point_prompt and requires a click/point prompt at runtime."
                    )
                    if frame is None:
                        support.warnings.append(message)
                    else:
                        support.issues.append(message)

    if not result_output_nodes:
        support.issues.append(
            QCoreApplication.translate(
                "CVMessages",
                "В графе нет узла «Выход результата». Добавьте его и подключите нужный "
                "итоговый результат.",
            )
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
    if normalized == "values":
        return frame.values
    if normalized == "text":
        return frame.text
    if normalized == "preview":
        return frame.preview_qimg
    if normalized == "point_prompt":
        return frame.get_point_prompt()
    if normalized == CVDataKind.TRANSFORM_2D.value:
        return dict(frame.data or {}).get("frame_transform_2d")
    return None


def _build_method_frame(
    base_frame: CVFrame,
    node: GraphNodeSpec,
    input_values: Dict[str, Any],
) -> CVFrame:
    if node.node_type in {"python_code", "ai_request"}:
        input_values = {port.kind: input_values[port.key] for port in node.inputs
                        if port.key in input_values}
    image_value = input_values.get("image")
    if image_value is None:
        image_value, _img_in_kind, _mask_cov = _get_effective_img(base_frame)
    prompt = dict(base_frame.prompt or {})
    has_point_input = any(
        str(getattr(port, "kind", "") or "").strip() == CVDataKind.POINT_PROMPT.value
        or str(getattr(port, "key", "") or "").strip() == "point"
        for port in (getattr(node, "inputs", ()) or ())
    )
    point_prompt = input_values.get("point")
    if has_point_input:
        if point_prompt is not None:
            prompt["point"] = point_prompt
        else:
            prompt.pop("point", None)
    frame = CVFrame(
        image=image_value,
        base_image=base_frame.base_image if base_frame.base_image is not None else image_value,
        mask=input_values.get("mask"),
        contours=input_values.get("contours"),
        detections=input_values.get("detections"),
        elements=input_values.get("elements"),
        values=input_values.get("values"),
        text=input_values.get("text"),
        preview_qimg=input_values.get("preview"),
        metrics={},
        data=dict(base_frame.data or {}),
        artifacts={},
        prompt=prompt,
    )
    if frame.base_image is None:
        frame.base_image = base_frame.base_image
    return frame


def _frame_source_identity(frame: CVFrame) -> tuple[tuple[str, str], ...]:
    return normalize_source_identity(
        dict(getattr(frame, "data", {}) or {})
    )


def _frame_generation_state(
    frame: CVFrame,
) -> tuple[int, int, tuple[tuple[str, str], ...]]:
    spatial = ensure_spatial_state(
        dict(getattr(frame, "data", {}) or {}),
        base_image=getattr(frame, "base_image", None),
        current_image=getattr(frame, "working_image", None),
    )
    return (
        int(spatial.spatial_generation),
        int(spatial.content_generation),
        _frame_source_identity(frame),
    )


def _frame_spatial_signature(frame: CVFrame) -> tuple[Any, ...]:
    state = ensure_spatial_state(
        dict(getattr(frame, "data", {}) or {}),
        base_image=getattr(frame, "base_image", None),
        current_image=getattr(frame, "working_image", None),
    )
    return (
        tuple(state.base_shape[:2]),
        tuple(state.current_shape[:2]),
        tuple(tuple(float(value) for value in row) for row in state.base_to_current),
        tuple(tuple(float(value) for value in row) for row in state.current_to_base),
        int(state.spatial_generation),
        state.pixel_mapping.encoded if state.pixel_mapping else "",
    )


def _frame_coherence_mismatch(
    frames_by_port: Dict[str, CVFrame | None],
    *, check_spatial: bool = True,
) -> dict[str, Any] | None:
    """Describe source/spatial disagreement among payload-carrying frames."""

    entries = [
        (str(port_key or ""), frame)
        for port_key, frame in frames_by_port.items()
        if isinstance(frame, CVFrame)
    ]
    if len(entries) < 2:
        return None

    source_by_port = {
        port_key: _frame_source_identity(frame)
        for port_key, frame in entries
    }
    declared_sources = [
        identity for identity in source_by_port.values() if identity
    ]
    if declared_sources and (
        len(declared_sources) != len(entries)
        or len(set(declared_sources)) != 1
    ):
        return {
            "kind": "source_identity",
            "ports": [port_key for port_key, _frame in entries],
            "source_identity_by_port": {
                port_key: dict(identity)
                for port_key, identity in source_by_port.items()
            },
        }

    if not check_spatial:
        return None
    spatial_by_port = {
        port_key: _frame_spatial_signature(frame)
        for port_key, frame in entries
    }
    if len(set(spatial_by_port.values())) != 1:
        return {
            "kind": "spatial_state",
            "ports": [port_key for port_key, _frame in entries],
            "spatial_generation_by_port": {
                port_key: int(signature[-2])
                for port_key, signature in spatial_by_port.items()
            },
            "current_shape_by_port": {
                port_key: list(signature[1])
                for port_key, signature in spatial_by_port.items()
            },
        }
    return None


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
            payload.get("values") is not None,
            payload.get("text") is not None,
            payload.get("preview") is not None,
        )
    )


def _build_preview_from_payload(payload: Dict[str, Any], *, reference_image=None) -> Optional[QImage]:
    preview = payload.get("preview")
    if isinstance(preview, QImage) and not preview.isNull():
        return preview
    image_value = payload.get("image")
    mask_value = payload.get("mask")
    if payload.get("elements") is not None or payload.get("detections") is not None:
        from ...utils.geometry_preview import build_geometry_preview
        return build_geometry_preview(image=image_value, mask=mask_value, contours=payload.get("contours"),
                                      elements=payload.get("elements"), detections=payload.get("detections"),
                                      reference_image=reference_image)
    return _output_mode_preview_qimage(image_value, mask_value, "auto")


def _build_contours_preview_qimage(
    contours: Any,
    *,
    reference_image: Any = None,
) -> Optional[QImage]:
    # No contour payload is different from an explicit empty contour result.
    # A text/values sink must not acquire a synthetic source-image preview.
    if contours is None:
        return None
    return build_contours_preview_qimage(
        contours,
        reference_image=reference_image,
    )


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


def _bounded_value_text(value: Any, *, depth: int = 0) -> str:
    """Display validated values without dumping arrays or unbounded containers."""
    if isinstance(value, np.ndarray):
        sample = value.reshape(-1)[:8].tolist()
        return f"ndarray {value.shape} {value.dtype}: {_bounded_value_text(sample, depth=depth + 1)}"
    if isinstance(value, (list, tuple, dict)):
        if depth >= 4:
            return f"{type(value).__name__} ({len(value)})"
        if isinstance(value, dict):
            parts = [f"{key}: {_bounded_value_text(item, depth=depth + 1)}"
                     for key, item in list(value.items())[:8]]
            text = "{" + ", ".join(parts) + (", …" if len(value) > 8 else "") + "}"
        else:
            parts = [_bounded_value_text(item, depth=depth + 1) for item in value[:8]]
            text = "[" + ", ".join(parts) + (", …" if len(value) > 8 else "") + "]"
    elif isinstance(value, np.generic):
        text = json.dumps(value.item(), ensure_ascii=False)
    else:
        text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 240 else text[:237] + "…"


def _build_payload_table(kind: str, value: Any) -> dict[str, Any] | None:
    normalized_kind = str(kind or "").strip()
    if value is None:
        return None

    if normalized_kind == "values":
        from ...programmable.values import CVValuePayload
        if not isinstance(value, CVValuePayload):
            return None
        raw = value.value
        if isinstance(raw, dict) and raw.get("schema") == "screph.cv.measurements.v1":
            from ...industrial.measurement_values import measurement_table
            try:
                table = measurement_table(value)
                table["title"] = QCoreApplication.translate("CVMethodGraphView", "Измерения")
                return table
            except (TypeError, ValueError):
                # Invalid authored data remains inspectable as ordinary values;
                # the Industrial consumer reports its semantic contract error.
                pass
        if isinstance(raw, dict):
            items = list(raw.items())[:200]
            total = len(raw)
        elif isinstance(raw, (list, tuple)):
            items = list(enumerate(raw[:200]))
            total = len(raw)
        elif isinstance(raw, np.ndarray):
            items = list(enumerate(raw.reshape(-1)[:200]))
            total = int(raw.size)
        else:
            items, total = [("value", raw)], 1
        return {"title": "Values", "columns": ["key", "value"],
                "rows": [{"key": str(key), "value": _bounded_value_text(item)} for key, item in items],
                "total_rows": total}

    if normalized_kind == "contours":
        # Keep the existing bounded point inspection alongside measurements.
        try:
            items = [value] if isinstance(value, np.ndarray) else list(value)
        except (TypeError, ValueError):
            items = [value]
        table = build_contour_measurements(items)
        table["columns"].append("points")
        for row in table["rows"]:
            row["points"] = _bounded_value_text(np.asarray(items[row["id"] - 1]).reshape(-1, 2).tolist())
        return table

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
            geometry_columns = [key for key in ("geometry_type", "geometry_format", "points", "pt", "size", "angle", "closed", "bbox_format", "support_points", "orientation_end", "rho", "theta", "response", "octave", "class_id")
                                if any(isinstance(item, dict) and key in item for item in value)]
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
                    "confidence": _table_row_value(item.get("confidence") if item.get("confidence") is not None else item.get("score")),
                    "bbox": _bounded_value_text(item["bbox"]) if item.get("bbox") is not None else "",
                }
                row.update({key: _bounded_value_text(item[key]) if key in item else "" for key in geometry_columns})
                rows.append(row)
            return {
                "title": "Elements",
                "columns": ["label", "text", "confidence", "bbox", *geometry_columns],
                "rows": rows,
                "total_rows": len(value),
            }
        return None

    if normalized_kind == "detections":
        if isinstance(value, (list, tuple)):
            rows: list[dict[str, str]] = []
            for item in list(value)[:200]:
                if not isinstance(item, dict):
                    rows.append({"value": _trim_payload_text(item, 180)})
                    continue
                row: dict[str, str] = {
                    "id": _table_row_value(item.get("id")),
                    "class_id": _table_row_value(item.get("class_id")),
                    "label": _table_row_value(
                        item.get("label") or item.get("class_name") or item.get("name")
                    ),
                    "confidence": _table_row_value(item.get("confidence") if item.get("confidence") is not None else item.get("score")),
                    "bbox": _bounded_value_text(item["bbox"]) if item.get("bbox") is not None else "",
                    "bbox_format": _table_row_value(item.get("bbox_format")),
                }
                rows.append(row)
            return {
                "title": "Detections",
                "columns": ["id", "class_id", "label", "confidence", "bbox", "bbox_format"],
                "rows": rows,
                "total_rows": len(value),
            }
        return None
    return None


def _describe_payload(
    kind: str,
    value: Any,
    *,
    reference_image: Any = None,
) -> dict[str, Any]:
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

    if normalized_kind == "values":
        from ...programmable.values import CVValuePayload
        details = value.summary() if isinstance(value, CVValuePayload) else {"classification": "invalid"}
        debug.update(details)
        from ...programmable.value_paths import scalar_field_suggestions
        debug["value_fields"] = scalar_field_suggestions(value)
        text = _bounded_value_text(value.value) if isinstance(value, CVValuePayload) else "invalid"
        return {"kind": normalized_kind, "summary": f"values {details}: {text}", "preview_qimg": None, "debug": debug, "table": _build_payload_table(normalized_kind, value)}

    if normalized_kind == "contours":
        table = _build_payload_table(normalized_kind, value)
        count = table["total_count"]
        debug["count"] = count
        summary = f"contours count={count}"
        preview_qimg = _build_contours_preview_qimage(
            value,
            reference_image=reference_image,
        )
        return {"kind": normalized_kind, "summary": summary, "preview_qimg": preview_qimg, "debug": debug, "table": table}

    if normalized_kind == "detections":
        table = _build_payload_table(normalized_kind, value)
        if isinstance(value, (list, tuple)):
            count = len(value)
            debug["count"] = count
            debug["sample_items"] = _build_sample_items(list(value))
            summary = f"detections count={count}"
            return {"kind": normalized_kind, "summary": summary, "preview_qimg": None, "debug": debug, "table": table}
        return {"kind": normalized_kind, "summary": "detections: invalid object collection",
                "preview_qimg": None, "debug": debug, "table": None}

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

    if normalized_kind == CVDataKind.TRANSFORM_2D.value:
        if isinstance(value, dict):
            matrix = value.get("matrix")
            model = str(value.get("model") or "unknown")
            direction = str(value.get("direction") or "unknown")
            valid = bool(value.get("valid", False))
            debug.update(
                {
                    "model": model,
                    "direction": direction,
                    "valid": valid,
                    "matrix": matrix,
                    "overlap_ratio": value.get("overlap_ratio"),
                    "residual": value.get("residual"),
                }
            )
            summary = (
                f"transform_2d {model} {direction} "
                f"valid={valid} overlap={value.get('overlap_ratio')}"
            )
        else:
            summary = f"transform_2d payload type {type(value).__name__}"
        return {
            "kind": normalized_kind,
            "summary": summary,
            "preview_qimg": None,
            "debug": debug,
            "table": None,
        }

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


def _build_port_payloads(
    ports,
    values: Dict[str, Any],
    *,
    reference_image: Any = None,
    frame: CVFrame | None = None,
    frames: Dict[str, CVFrame | None] | None = None,
) -> list[dict[str, Any]]:
    from .payload_metadata import attach_payload_inspection

    payloads: list[dict[str, Any]] = []
    preview_cache: dict[int, QImage | None] = {}
    for port in (ports or ()):
        port_key = str(getattr(port, "key", "") or "")
        port_kind = str(getattr(port, "kind", "") or "")
        value = values.get(port_key)
        payload = _describe_payload(
            port_kind,
            value,
            reference_image=reference_image,
        )
        payload = attach_payload_inspection(
            payload, value,
            frame=frames.get(port_key, frame) if frames is not None else frame,
            format_value=_bounded_value_text, preview_cache=preview_cache,
        )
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
                **({"inspection_preview": payload["inspection_preview"]} if "inspection_preview" in payload else {}),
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
    reference_image: Any = None,
    frame: CVFrame | None = None,
) -> dict[str, Any]:
    from .payload_metadata import attach_payload_inspection

    kind = _resolve_edge_kind(edge, nodes_by_id)
    payload = _describe_payload(
        kind,
        value,
        reference_image=reference_image,
    )
    payload = attach_payload_inspection(payload, value, frame=frame,
        format_value=_bounded_value_text, preview_cache={})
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
        **({"inspection_preview": payload["inspection_preview"]} if "inspection_preview" in payload else {}),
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
            return None, "shape_mismatch"
        merged = np.maximum(array_a, array_b)
        if isinstance(mask_a, np.ndarray):
            merged = merged.astype(mask_a.dtype, copy=False)
        return merged, None
    except Exception:
        return None, "merge_failed"


def _merge_image_values(image_a: Any, image_b: Any) -> tuple[Any, str | None]:
    if image_a is None:
        return _clone_runtime_value(image_b), None
    if image_b is None:
        return _clone_runtime_value(image_a), None
    try:
        array_a = np.asarray(image_a)
        array_b = np.asarray(image_b)
        if array_a.shape != array_b.shape:
            return None, "shape_mismatch"
        if not np.issubdtype(array_a.dtype, np.number) or not np.issubdtype(array_b.dtype, np.number):
            return None, "non_numeric"

        merged = (array_a.astype(np.float32) + array_b.astype(np.float32)) / 2.0
        if np.issubdtype(array_a.dtype, np.integer):
            info = np.iinfo(array_a.dtype)
            merged = np.clip(np.rint(merged), info.min, info.max).astype(array_a.dtype)
        else:
            merged = merged.astype(array_a.dtype, copy=False)
        return merged, None
    except Exception:
        return None, "merge_failed"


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
    compiled_plan: CompiledGraphPlan | None = None,
    checkpoint=None,
    python_executable: str | None = None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    # Keep the public runtime entrypoint stable while the execution engine lives
    # in a dedicated module. This keeps graph runtime/UI contracts intact and
    # makes it easier to evolve lazy branching separately from the payload/debug layer.
    from .lazy_runtime import run_lazy_method_flow_on_frame_traced

    return run_lazy_method_flow_on_frame_traced(
        frame,
        spec,
        panel=panel,
        compiled_plan=compiled_plan,
        checkpoint=checkpoint,
        python_executable=python_executable,
    )
