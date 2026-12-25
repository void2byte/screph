from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QApplication

from ...methods.core.output_modes import normalize_output_modes, output_mode_labels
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


def _node_output_modes(node: GraphNodeSpec) -> tuple[str, ...]:
    try:
        value = (getattr(node, "params", {}) or {}).get("output_mode")
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read output_mode node_id=%s",
            str(getattr(node, "id", "") or ""),
            exc_info=exc,
        )
        value = None
    return normalize_output_modes(value)


def _result_mode_key(node: GraphNodeSpec) -> str:
    output_modes = _node_output_modes(node)
    if len(output_modes) > 1:
        return "multi"
    if output_modes:
        return output_modes[0]
    return "binary"


def _result_mode_label(node: GraphNodeSpec) -> str:
    output_modes = _node_output_modes(node)
    if len(output_modes) > 1:
        return ", ".join(output_mode_labels(output_modes))
    mode = _result_mode_key(node)
    if mode == "cutout":
        return QCoreApplication.translate('CVMethodGraphView', "вырезка")
    if mode == "grayscale":
        return QCoreApplication.translate('CVMethodGraphView', "оттенки серого")
    return QCoreApplication.translate('CVMethodGraphView', "бинарная маска")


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
        "display_name": key or kind or ("output" if is_output else "input"),
        "display_text": _node_port_display_text(port, is_output=is_output),
        "match_keys": {key} if key else set(),
        "display_role": "port",
    }


def _supports_collapsed_result_output(node: GraphNodeSpec) -> bool:
    if node.node_type in {"graph_subgraph", "graph_repeat", "roi_map", "python_code", "ai_request"}:
        return False
    if len(_node_output_modes(node)) > 1:
        return False
    output_keys = {
        str(getattr(port, "key", "") or "").strip()
        for port in (getattr(node, "outputs", ()) or ())
    }
    return "mask" in output_keys and "image" in output_keys


def _build_display_port_entries(node: GraphNodeSpec, *, is_output: bool) -> list[dict[str, Any]]:
    raw_ports = list(getattr(node, "outputs", ()) if is_output else getattr(node, "inputs", ()) or ())
    if node.node_type in {"graph_subgraph", "graph_repeat", "graph_input"}:
        return [{**_raw_port_info(port, is_output=is_output), "display_text": str(port.label or port.key)} for port in raw_ports]
    if not is_output or not _supports_collapsed_result_output(node):
        return [_raw_port_info(port, is_output=is_output) for port in raw_ports]

    ports_by_key = {
        str(getattr(port, "key", "") or "").strip(): port
        for port in raw_ports
    }
    preferred_key = "mask" if _result_mode_key(node) == "binary" else "image"
    preferred_port = ports_by_key.get(preferred_key) or ports_by_key.get("mask") or ports_by_key.get("image")
    if preferred_port is None:
        return [_raw_port_info(port, is_output=is_output) for port in raw_ports]

    collapsed_kind = str(getattr(preferred_port, "kind", "") or "").strip()
    collapsed_optional = bool(getattr(preferred_port, "optional", False))
    collapsed_match_keys = {
        key
        for key in ("mask", "image")
        if key in ports_by_key
    }
    collapsed_display = {
        "direction": "output",
        "is_output": True,
        "key": str(getattr(preferred_port, "key", "") or "").strip(),
        "kind": collapsed_kind,
        "optional": collapsed_optional,
        "display_name": QCoreApplication.translate('CVMethodGraphView', "результат"),
        "display_text": _result_mode_label(node),
        "match_keys": collapsed_match_keys,
        "display_role": "collapsed_result",
        "display_mode": _result_mode_key(node),
        "display_mode_label": _result_mode_label(node),
    }

    entries: list[dict[str, Any]] = []
    collapsed_added = False
    for port in raw_ports:
        key = str(getattr(port, "key", "") or "").strip()
        if key in {"mask", "image"}:
            if not collapsed_added:
                entries.append(collapsed_display)
                collapsed_added = True
            continue
        entries.append(_raw_port_info(port, is_output=is_output))
    if not collapsed_added:
        entries.insert(0, collapsed_display)
    return entries


def _estimated_node_total_width(node: GraphNodeSpec) -> float:
    app = QApplication.instance()
    base_font = app.font() if app is not None else QFont()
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
    width = max(240.0, header_width, body_metrics.horizontalAdvance(node_type_text) + 24.0,
                (ports_width * 2.0) + 40.0)
    stored_size = get_graph_node_layout_size(node)
    if stored_size is not None:
        width = max(width, float(stored_size[0]))
    return width
