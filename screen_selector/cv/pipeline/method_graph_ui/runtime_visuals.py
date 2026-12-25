from __future__ import annotations

from typing import Dict, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from .runtime_state import runtime_state_badge


_PAYLOAD_KIND_COLORS: Dict[str, QColor] = {
    "image": QColor(100, 170, 255),
    "mask": QColor(96, 214, 134),
    "contours": QColor(255, 159, 92),
    "detections": QColor(244, 110, 122),
    "elements": QColor(169, 120, 255),
    "text": QColor(255, 205, 96),
    "bool": QColor(240, 192, 96),
    "point_prompt": QColor(214, 120, 240),
    "preview": QColor(96, 210, 214),
}

_PAYLOAD_KIND_BADGES: Dict[str, str] = {
    "image": "IMG",
    "mask": "MASK",
    "contours": "CNTR",
    "detections": "DETS",
    "elements": "ELMS",
    "text": "TEXT",
    "bool": "BOOL",
    "point_prompt": "POINT",
    "preview": "PREV",
}


def payload_kind_color(kind: str, *, inactive: bool = False) -> QColor:
    normalized = str(kind or "").strip()
    color = QColor(_PAYLOAD_KIND_COLORS.get(normalized, QColor(118, 164, 255)))
    if inactive:
        color.setRed(min(color.red() + 32, 255))
        color.setGreen(min(color.green() + 32, 255))
        color.setBlue(min(color.blue() + 32, 255))
        color.setAlpha(90)
    return color


def payload_kind_badge(kind: str) -> str:
    normalized = str(kind or "").strip()
    return _PAYLOAD_KIND_BADGES.get(normalized, normalized[:4].upper() or "DATA")


def collect_runtime_payload_kinds(entry: Dict[str, object], *, limit: int = 3) -> List[str]:
    kinds: List[str] = []
    for payload in entry.get("output_payloads") or []:
        if not isinstance(payload, dict):
            continue
        if not bool(payload.get("available", False)):
            continue
        kind = str(payload.get("kind") or "").strip()
        if not kind or kind in kinds:
            continue
        kinds.append(kind)
        if len(kinds) >= max(limit, 1):
            break
    return kinds


def build_runtime_legend_html() -> str:
    parts: List[str] = []
    for kind in ("image", "mask", "contours", "detections", "elements", "text", "point_prompt"):
        color = payload_kind_color(kind)
        parts.append(
            "<span style=\""
            f"background-color: rgba({color.red()}, {color.green()}, {color.blue()}, 0.85); "
            "color: #0f141b; border-radius: 8px; padding: 2px 6px; margin-right: 4px; "
            "font-weight: 600;\">"
            f"{payload_kind_badge(kind)}"
            "</span>"
        )
    parts.append(
        "<span style=\"color: #c3cdda;\">"
        "Selected flow stays solid, rejected branches become dashed, fallback paths are emphasized, missing/error paths fade, and control/merge edges carry semantic labels."
        "</span>"
    )
    return " ".join(parts)


def edge_state_pen_style(state: str) -> Qt.PenStyle:
    normalized = str(state or "").strip()
    if normalized == "rejected":
        return Qt.PenStyle.DashLine
    if normalized == "fallback":
        return Qt.PenStyle.DashDotLine
    if normalized in {"missing", "inactive", "error"}:
        return Qt.PenStyle.DotLine
    return Qt.PenStyle.SolidLine


def edge_state_badge(state: str) -> str:
    return runtime_state_badge(state)


def edge_semantic_label(edge, source_node=None, target_node=None) -> str:
    source_type = str(getattr(source_node, "node_type", "") or "")
    target_type = str(getattr(target_node, "node_type", "") or "")
    source_port = str(getattr(edge, "source_port_key", "") or "")
    target_port = str(getattr(edge, "target_port_key", "") or "")

    if source_type == "const_bool" and source_port == "value":
        try:
            value = bool(getattr(source_node, "params", {}).get("value", False))
            return "TRUE" if value else "FALSE"
        except Exception:
            return "BOOL"

    if target_type in {"if_image", "if_mask"}:
        if target_port == "condition":
            return "COND"
        if target_port.startswith("true_"):
            return "TRUE"
        if target_port.startswith("false_"):
            return "FALSE"

    if target_type in {"merge_image", "image_blend"}:
        if target_port == "image_a":
            return "A"
        if target_port == "image_b":
            return "B"

    if target_type in {"merge_mask", "mask_combine"}:
        if target_port == "mask_a":
            return "A"
        if target_port == "mask_b":
            return "B"

    if source_type == "merge_image" and source_port == "image":
        return "BLEND"
    if source_type == "merge_mask" and source_port == "mask":
        return "UNION"

    return ""
