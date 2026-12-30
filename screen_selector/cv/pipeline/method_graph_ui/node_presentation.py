from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication

from .models import GraphNodeRole, GraphNodeSpec, get_graph_node_layout_size
from . import extract_contours_contract as contour_contract
from .node_chrome_layout import NODE_RESIZE_FOOTER_HEIGHT, node_header_min_width
from .control_presentation import control_title


logger = logging.getLogger(__name__)


def _estimated_node_total_height(node: GraphNodeSpec) -> float:
    inputs_count = len(_build_display_port_entries(node, is_output=False))
    outputs_count = len(_build_display_port_entries(node, is_output=True))
    count = max(inputs_count, outputs_count, 2)
    body_height = 26.0 + count * 18.0 + 12.0 + NODE_RESIZE_FOOTER_HEIGHT
    return 28.0 + body_height


def _node_port_display_text(port: object, *, is_output: bool) -> str:
    key = str(getattr(port, "key", "") or "").strip()
    kind = str(getattr(port, "kind", "") or "").strip()
    labels = {
        "condition": QCoreApplication.translate('CVMethodGraphView', "Условие"),
        "image": QCoreApplication.translate('CVMethodGraphView', "Изображение"),
        "images": QCoreApplication.translate('CVMethodGraphView', "Изображения"),
        "masks": QCoreApplication.translate('CVMethodGraphView', "Маски"),
        "mask": QCoreApplication.translate('CVMethodGraphView', "Маска"),
        "contours": QCoreApplication.translate('CVMethodGraphView', "Контуры"),
        "detections": QCoreApplication.translate('CVMethodGraphView', "Объекты"),
        "elements": QCoreApplication.translate('CVMethodGraphView', "Элементы"),
        "values": QCoreApplication.translate('CVMethodGraphView', "Данные"),
        "text": QCoreApplication.translate('CVMethodGraphView', "Текст"),
        "point_prompt": QCoreApplication.translate('CVMethodGraphView', "Точка"),
        "preview": QCoreApplication.translate('CVMethodGraphView', "Предпросмотр"),
    }
    if key.startswith("true_"):
        return QCoreApplication.translate('CVMethodGraphView', "Да")
    if key.startswith("false_"):
        return QCoreApplication.translate('CVMethodGraphView', "Нет")
    return labels.get(key, str(getattr(port, "label", "") or key or kind))


_AUTHORED_PORT_NODES = {"graph_subgraph", "graph_repeat", "graph_input", "python_code", "ai_request"}


def port_display_text(node: GraphNodeSpec, port: object, *, is_output: bool) -> str:
    """The name of a port as people see it; a name given by the person stays as it is."""
    # A new nested workflow names its picture itself, with the same words as in the catalog.
    named_by_program = (port.key, port.label) == ("image", "Изображение")
    if node.node_type in _AUTHORED_PORT_NODES and not named_by_program:
        return port.label or port.key
    return _node_port_display_text(port, is_output=is_output)


def _node_param_bool(node: GraphNodeSpec, key: str) -> bool:
    try:
        return bool((getattr(node, "params", {}) or {}).get(str(key or ""), False))
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read bool node param node_id=%s key=%s",
            str(getattr(node, "id", "") or ""),
            str(key or ""),
            exc_info=exc,
        )
        return False


def _node_param_text(node: GraphNodeSpec, key: str) -> str:
    try:
        value = (getattr(node, "params", {}) or {}).get(str(key or ""))
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read text node param node_id=%s key=%s",
            str(getattr(node, "id", "") or ""),
            str(key or ""),
            exc_info=exc,
        )
        value = None
    return str(value or "").strip().lower()


def _node_param_value(node: GraphNodeSpec, key: str, default: object = None) -> object:
    try:
        return (getattr(node, "params", {}) or {}).get(str(key or ""), default)
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read node param node_id=%s key=%s",
            str(getattr(node, "id", "") or ""),
            str(key or ""),
            exc_info=exc,
        )
        return default


def _compact_number(value: object, *, decimals: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        return str(value or "")
    if number.is_integer():
        return str(int(number))
    text = f"{number:.{int(decimals)}f}".rstrip("0").rstrip(".")
    return text or "0"


def _node_preprocess_summary(node: GraphNodeSpec) -> str:
    node_type = str(getattr(node, "node_type", "") or "").strip()
    if node_type == "preprocess_grayscale":
        return "image -> image | 3 channels" if _node_param_bool(node, "keep_channels") else "image -> image | gray"
    if node_type == "preprocess_brightness_contrast":
        alpha = _compact_number(_node_param_value(node, "alpha", 1.0))
        beta = _compact_number(_node_param_value(node, "beta", 0), decimals=0)
        return f"image -> image | contrast {alpha} | bright {beta}"
    if node_type == "preprocess_gamma":
        gamma = _compact_number(_node_param_value(node, "gamma", 1.0))
        return f"image -> image | gamma {gamma}"
    if node_type == "preprocess_gaussian_blur":
        kernel = _compact_number(_node_param_value(node, "kernel", 3), decimals=0)
        sigma = _compact_number(_node_param_value(node, "sigma", 0.0))
        return f"image -> image | k {kernel} | sigma {sigma}"
    if node_type == "preprocess_median_blur":
        kernel = _compact_number(_node_param_value(node, "kernel", 3), decimals=0)
        return f"image -> image | k {kernel}"
    if node_type == "preprocess_clahe":
        mode = str(_node_param_value(node, "color_mode", "lab_l") or "lab_l")
        clip = _compact_number(_node_param_value(node, "clip_limit", 2.0))
        grid = _compact_number(_node_param_value(node, "tile_grid", 8), decimals=0)
        return f"image -> image | {mode} | clip {clip} | grid {grid}"
    if node_type == "preprocess_resize":
        mode = str(_node_param_value(node, "mode", "scale") or "scale")
        scale = _compact_number(_node_param_value(node, "scale", 1.0))
        width = _compact_number(_node_param_value(node, "width", 0), decimals=0)
        height = _compact_number(_node_param_value(node, "height", 0), decimals=0)
        if mode == "scale":
            return f"image -> image | resize {scale}x"
        return f"image -> image | {mode} | {width}x{height}"
    if node_type == "preprocess_crop_pad":
        left = _compact_number(_node_param_value(node, "left", 0), decimals=0)
        top = _compact_number(_node_param_value(node, "top", 0), decimals=0)
        right = _compact_number(_node_param_value(node, "right", 0), decimals=0)
        bottom = _compact_number(_node_param_value(node, "bottom", 0), decimals=0)
        return f"image -> image | L{left} T{top} R{right} B{bottom}"
    if node_type == "preprocess_rotate":
        angle = _compact_number(_node_param_value(node, "angle", 0.0), decimals=1)
        expand = "expand" if _node_param_bool(node, "expand_canvas") else "same canvas"
        return f"image -> image | {angle} deg | {expand}"
    if node_type == "preprocess_deskew":
        algorithm = str(_node_param_value(node, "algorithm", "projection_profile") or "projection_profile")
        max_angle = _compact_number(_node_param_value(node, "max_angle", 7.0), decimals=1)
        return f"image -> image | deskew {algorithm} | +/-{max_angle} deg"
    return ""


def _node_subtitle_text(
    node: GraphNodeSpec,
    *,
    graph_spec=None,
    extract_contours_mode: str = contour_contract.EXTRACT_CONTOURS_DISCONNECTED_MODE,
) -> str:
    from .control_contracts import control_defaults
    node_type = str(node.node_type or "")
    params = {**(control_defaults(node_type) or {}), **dict(node.params or {})}
    if node_type in {"graph_subgraph", "roi_map", "graph_repeat"}:
        definition = params.get("definition") or {}
        title = str(definition.get("title", ""))
        version = definition.get("revision", "?")
        if node_type == "roi_map":
            return QCoreApplication.translate('CVMethodGraphView', "{title} · v{version} · до {limit} объектов").format(title=title, version=version, limit=params.get("max_items", 100))
        if node_type == "graph_repeat":
            return QCoreApplication.translate('CVMethodGraphView', "{title} · v{version} · до {limit} повторов").format(title=title, version=version, limit=params.get("max_iterations", 5))
        return f"{title} · v{version}"
    if node_type == "graph_input":
        return f"{params.get('name', 'value')} · {params.get('kind', 'values')}"
    symbols = {"eq": "=", "ne": "≠", "ge": "≥", "gt": ">", "le": "≤", "lt": "<"}
    if node_type == "place_roi_masks":
        return f"ROI · {params.get('mask_key', 'mask')} → max"
    if node_type == "collect_detections":
        return "N × detections → detections"
    if node_type == "mask_combine":
        return {"union": "A ∪ B", "intersection": "A ∩ B", "subtract": "A − B", "xor": "A XOR B"}.get(str(params.get("operation")), "?")
    if node_type == "image_blend":
        return QCoreApplication.translate('CVMethodGraphView', "Доля B: {percent} %").format(percent=_compact_number(params.get("percent_b")))
    if node_type == "extract_value":
        path = params.get("path") or QCoreApplication.translate('CVMethodGraphView', "всё значение")
        return str(path)
    if "threshold" in params and node_type.startswith("condition_"):
        return f"{symbols.get(str(params.get('operator')), '?')} {params['threshold']}" + (" %" if node_type == "condition_mask" else "")
    if node_type == "condition_value":
        path = params.get("path") or QCoreApplication.translate('CVMethodGraphView', "значение")
        return f"{path} {symbols.get(str(params.get('operator')), '?')} {params.get('expected')!r}"
    if node_type == "condition_text":
        labels = {"contains": QCoreApplication.translate('CVMethodGraphView', "содержит"),
                  "equals": QCoreApplication.translate('CVMethodGraphView', "совпадает"),
                  "starts_with": QCoreApplication.translate('CVMethodGraphView', "начинается с"),
                  "nonempty": QCoreApplication.translate('CVMethodGraphView', "непустой текст")}
        return f"{labels.get(str(params.get('operator')), '')} {params.get('text', '')}".strip()
    if node_type == "logic_boolean":
        return {"and": "A AND B", "or": "A OR B", "xor": "A XOR B", "not": "NOT A"}.get(str(params.get("operator")), "")
    summary = _node_preprocess_summary(node)
    if summary:
        return summary
    if str(getattr(node, "node_type", "") or "").strip() == "extract_contours":
        mode = (
            contour_contract.extract_contours_input_mode(graph_spec, str(node.id or ""))
            if graph_spec is not None
            else extract_contours_mode
        )
        return contour_contract.extract_contours_mode_subtitle(mode)
    return str(getattr(node, "node_type", "") or "")


def _raw_port_info(port: object, *, is_output: bool) -> dict[str, Any]:
    direction = "output" if is_output else "input"
    key = str(getattr(port, "key", "") or "").strip()
    kind = str(getattr(port, "kind", "") or "").strip()
    optional = bool(getattr(port, "optional", False))
    return {
        "direction": direction,
        "is_output": bool(is_output),
        "key": key,
        "kind": kind,
        "optional": optional,
        "multi_input": port.multi_input,
        "display_name": key or kind or ("output" if is_output else "input"),
        "display_text": _node_port_display_text(port, is_output=is_output),
    }


def _build_display_port_entries(node: GraphNodeSpec, *, is_output: bool) -> list[dict[str, Any]]:
    """One connector per declared port, independent of the selected preview mode."""
    entries = []
    for port in (node.outputs if is_output else node.inputs):
        entry = _raw_port_info(port, is_output=is_output)
        entry["display_text"] = port_display_text(node, port, is_output=is_output)
        if port.multi_input:
            entry["display_text"] += " ×N"
        entries.append(entry)
    return entries


def _estimated_node_total_width(node: GraphNodeSpec) -> float:
    stored_size = get_graph_node_layout_size(node)
    minimum_width = max(240.0, stored_size[0] if stored_size else 0.0)
    app = QGuiApplication.instance()
    if not isinstance(app, QGuiApplication):
        # A detached MCP draft has no font database until a GUI exists.
        return minimum_width
    base_font = app.font()
    title_font = QFont(base_font)
    title_font.setBold(True)
    body_font = QFont(base_font)
    body_font.setBold(False)
    title_metrics = QFontMetricsF(title_font)
    body_metrics = QFontMetricsF(body_font)

    title_text = control_title(node.node_type, str(getattr(node, "title", "") or getattr(node, "node_type", "") or ""))
    node_type_text = str(getattr(node, "node_type", "") or "")
    title_width = title_metrics.horizontalAdvance(title_text)

    input_width = max(
        (
            body_metrics.horizontalAdvance(str(port.get("display_text") or ""))
            for port in _build_display_port_entries(node, is_output=False)
        ),
        default=0.0,
    )
    output_width = max(
        (
            body_metrics.horizontalAdvance(str(port.get("display_text") or ""))
            for port in _build_display_port_entries(node, is_output=True)
        ),
        default=0.0,
    )
    ports_width = max(input_width, output_width)

    # Reserve the normal runtime badge before execution; running a graph must
    # not consume the title space or resize every newly authored card.
    header_width = node_header_min_width(
        validation=False, runtime=True, locked=False, disabled=not node.enabled,
        title_width=title_width + 2.0,
    )
    return max(minimum_width, header_width, body_metrics.horizontalAdvance(node_type_text) + 24.0,
               (ports_width * 2.0) + 40.0)
