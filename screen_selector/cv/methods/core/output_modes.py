from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from ...utils.roi import numpy_mask_to_qimage


OUTPUT_MODE_ORDER: Tuple[str, ...] = ("binary", "grayscale", "cutout")
OUTPUT_MODE_LABELS: Dict[str, str] = {
    "binary": "Mask",
    "grayscale": "Grayscale",
    "cutout": "Cutout",
}
OUTPUT_MODE_TO_KIND: Dict[str, str] = {
    "binary": "mask",
    "grayscale": "grayscale",
    "cutout": "cutout",
}
OUTPUT_KIND_TO_MODE: Dict[str, str] = {
    "mask": "binary",
    "grayscale": "grayscale",
    "cutout": "cutout",
}
DEFAULT_OUTPUT_MODES: Tuple[str, ...] = ("binary",)
OUTPUT_SELECTION_METADATA_KEY = "output_selection"


def _ensure_mask_uint8(mask: Any) -> Optional[np.ndarray]:
    if mask is None:
        return None
    if not isinstance(mask, np.ndarray):
        try:
            mask = np.asarray(mask)
        except Exception:
            return None
    if mask.ndim == 3:
        try:
            mask = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY)
        except Exception:
            try:
                mask = mask[:, :, 0]
            except Exception:
                return None
    if mask.dtype != np.uint8:
        try:
            mask = mask.astype(np.uint8, copy=False)
        except Exception:
            mask = mask.astype(np.uint8)
    return mask


def _as_values(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def normalize_output_modes(
    value: Any,
    *,
    default: Iterable[str] | None = DEFAULT_OUTPUT_MODES,
) -> Tuple[str, ...]:
    raw_values = _as_values(value)
    normalized_raw: List[str] = []
    for item in raw_values:
        text = str(item or "").strip().lower()
        if not text or text == "auto":
            continue
        normalized_raw.append(text)

    selected = [
        mode
        for mode in OUTPUT_MODE_ORDER
        if mode in set(normalized_raw)
    ]
    if selected:
        return tuple(selected)

    fallback = [
        mode
        for mode in OUTPUT_MODE_ORDER
        if mode in set(str(item or "").strip().lower() for item in _as_values(default))
    ]
    if fallback:
        return tuple(fallback)
    return ()


def primary_output_mode(
    value: Any,
    *,
    default: Iterable[str] | None = DEFAULT_OUTPUT_MODES,
) -> str:
    normalized = normalize_output_modes(value, default=default)
    if normalized:
        return str(normalized[0])
    if default:
        for item in _as_values(default):
            text = str(item or "").strip().lower()
            if text in OUTPUT_MODE_ORDER:
                return text
    return "binary"


def output_mode_to_kind(value: Any) -> str:
    mode = primary_output_mode(value, default=())
    return OUTPUT_MODE_TO_KIND.get(mode, "mask")


def output_kind_to_mode(value: Any) -> str:
    text = str(value or "").strip().lower()
    return OUTPUT_KIND_TO_MODE.get(text, primary_output_mode(text, default=()))


def normalize_output_kinds(
    value: Any,
    *,
    default: Iterable[str] | None = None,
) -> Tuple[str, ...]:
    raw_values = _as_values(value)
    normalized = []
    for item in raw_values:
        mode = output_kind_to_mode(item)
        kind = OUTPUT_MODE_TO_KIND.get(mode, "")
        if kind and kind not in normalized:
            normalized.append(kind)
    if normalized:
        return tuple(normalized)
    if default:
        return normalize_output_kinds(default, default=None)
    return ()


def output_display_label(value: Any) -> str:
    mode = output_kind_to_mode(value)
    return OUTPUT_MODE_LABELS.get(mode, str(value or ""))


def output_mode_labels(
    value: Any,
    *,
    default: Iterable[str] | None = DEFAULT_OUTPUT_MODES,
) -> Tuple[str, ...]:
    return tuple(
        OUTPUT_MODE_LABELS.get(mode, mode)
        for mode in normalize_output_modes(value, default=default)
    )


def resolve_selected_output_modes(
    metadata: Any,
    *,
    available_output_kinds: Iterable[str] | None = None,
    default: Iterable[str] | None = (),
) -> Tuple[str, ...]:
    payload = metadata if isinstance(metadata, dict) else {}
    config_snapshot = payload.get("config_snapshot")
    if not isinstance(config_snapshot, dict):
        config_snapshot = {}
    snapshot_metadata = config_snapshot.get("metadata")
    if not isinstance(snapshot_metadata, dict):
        snapshot_metadata = {}
    nested_metadata = payload.get("metadata")
    if not isinstance(nested_metadata, dict):
        nested_metadata = {}

    candidate_values = (
        payload.get("selected_output_modes"),
        nested_metadata.get("selected_output_modes"),
        snapshot_metadata.get("selected_output_modes"),
        config_snapshot.get("ui_params", {}).get("output_mode")
        if isinstance(config_snapshot.get("ui_params"), dict)
        else None,
        config_snapshot.get("single_method_params", {}).get("output_mode")
        if isinstance(config_snapshot.get("single_method_params"), dict)
        else None,
        config_snapshot.get("canonical_params", {}).get("output_mode")
        if isinstance(config_snapshot.get("canonical_params"), dict)
        else None,
        payload.get("applied_config", {}).get("output_mode")
        if isinstance(payload.get("applied_config"), dict)
        else None,
    )

    selected = ()
    for candidate in candidate_values:
        selected = normalize_output_modes(candidate, default=())
        if selected:
            break

    if available_output_kinds:
        allowed_modes = {
            output_kind_to_mode(kind)
            for kind in available_output_kinds
            if output_kind_to_mode(kind)
        }
        if selected:
            selected = tuple(mode for mode in selected if mode in allowed_modes)
        if selected:
            return selected
        fallback = tuple(mode for mode in OUTPUT_MODE_ORDER if mode in allowed_modes)
        if fallback:
            return fallback

    if selected:
        return selected
    return normalize_output_modes(default, default=())


def build_single_output_preview_qimage(
    img_in: Any,
    mask: Any,
    output_mode: Any,
    *,
    fallback_preview: Optional[QImage] = None,
) -> Optional[QImage]:
    mask_uint8 = _ensure_mask_uint8(mask)
    mode = primary_output_mode(output_mode, default=())

    if mode == "binary":
        if mask_uint8 is not None:
            return numpy_mask_to_qimage(mask_uint8)
        if isinstance(fallback_preview, QImage) and not fallback_preview.isNull():
            return fallback_preview

    if mask_uint8 is None:
        if isinstance(img_in, np.ndarray) and img_in.size > 0:
            try:
                if img_in.ndim == 3 and img_in.shape[2] == 3:
                    if mode == "grayscale":
                        gray = cv2.cvtColor(img_in, cv2.COLOR_BGR2GRAY)
                        h, w = gray.shape[:2]
                        return QImage(
                            gray.data,
                            w,
                            h,
                            w,
                            QImage.Format.Format_Grayscale8,
                        ).copy()
                    rgb = cv2.cvtColor(img_in, cv2.COLOR_BGR2RGB)
                    h, w = rgb.shape[:2]
                    return QImage(
                        rgb.data,
                        w,
                        h,
                        w * 3,
                        QImage.Format.Format_RGB888,
                    ).copy()
                if img_in.ndim == 2:
                    h, w = img_in.shape[:2]
                    return QImage(
                        img_in.data,
                        w,
                        h,
                        w,
                        QImage.Format.Format_Grayscale8,
                    ).copy()
            except Exception:
                pass
        if isinstance(fallback_preview, QImage) and not fallback_preview.isNull():
            return fallback_preview
        return None

    if mode == "binary":
        return numpy_mask_to_qimage(mask_uint8)

    if not isinstance(img_in, np.ndarray) or img_in.size == 0:
        if isinstance(fallback_preview, QImage) and not fallback_preview.isNull():
            return fallback_preview
        return numpy_mask_to_qimage(mask_uint8)

    try:
        if img_in.ndim == 3 and img_in.shape[2] == 3:
            b, g, r = cv2.split(img_in)
            if mode == "cutout":
                rgba = cv2.merge([r, g, b, mask_uint8])
                h, w = rgba.shape[:2]
                return QImage(
                    rgba.data,
                    w,
                    h,
                    w * 4,
                    QImage.Format.Format_RGBA8888,
                ).copy()
            if mode == "grayscale":
                gray = cv2.cvtColor(img_in, cv2.COLOR_BGR2GRAY)
                rgba = cv2.merge([gray, gray, gray, mask_uint8])
                h, w = rgba.shape[:2]
                return QImage(
                    rgba.data,
                    w,
                    h,
                    w * 4,
                    QImage.Format.Format_RGBA8888,
                ).copy()
        if img_in.ndim == 2 and mode in {"cutout", "grayscale"}:
            rgba = cv2.merge([img_in, img_in, img_in, mask_uint8])
            h, w = rgba.shape[:2]
            return QImage(
                rgba.data,
                w,
                h,
                w * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()
    except Exception:
        return numpy_mask_to_qimage(mask_uint8)

    return numpy_mask_to_qimage(mask_uint8)


def _compose_multi_output_preview(
    entries: List[Tuple[str, QImage]],
) -> Tuple[Optional[QImage], List[Dict[str, Any]]]:
    if not entries:
        return None, []
    if len(entries) == 1:
        return entries[0][1], []

    spacing = 10
    padding = 8
    label_height = 20
    tile_widths = [max(1, int(image.width())) for _, image in entries]
    tile_heights = [max(1, int(image.height())) for _, image in entries]
    max_tile_height = max(tile_heights)
    total_width = padding * 2 + sum(tile_widths) + spacing * (len(entries) - 1)
    total_height = padding * 2 + max_tile_height + label_height

    canvas = QImage(
        total_width,
        total_height,
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    canvas.fill(QColor(18, 22, 28, 255))

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    font = QFont()
    font.setPointSize(8)
    painter.setFont(font)

    x = padding
    tiles: List[Dict[str, Any]] = []
    for mode, image in entries:
        width = max(1, int(image.width()))
        height = max(1, int(image.height()))
        top = padding + max(0, (max_tile_height - height) // 2)
        image_rect = QRect(x, top, width, height)
        label_rect = QRect(x, padding + max_tile_height, width, label_height)
        painter.fillRect(image_rect.adjusted(-1, -1, 1, 1), QColor(42, 49, 58, 255))
        painter.drawImage(image_rect, image)
        painter.setPen(QColor(220, 226, 232, 255))
        painter.drawText(
            label_rect,
            int(Qt.AlignmentFlag.AlignCenter),
            OUTPUT_MODE_LABELS.get(mode, mode),
        )
        tiles.append(
            {
                "mode": mode,
                "rect": (
                    int(image_rect.x()),
                    int(image_rect.y()),
                    int(image_rect.width()),
                    int(image_rect.height()),
                ),
                "label_rect": (
                    int(label_rect.x()),
                    int(label_rect.y()),
                    int(label_rect.width()),
                    int(label_rect.height()),
                ),
            }
        )
        x += width + spacing
    painter.end()
    return canvas, tiles


def build_output_preview_bundle(
    img_in: Any,
    mask: Any,
    output_modes: Any,
    *,
    fallback_preview: Optional[QImage] = None,
) -> Tuple[Optional[QImage], List[Dict[str, Any]]]:
    selected = normalize_output_modes(output_modes)
    if len(selected) <= 1:
        mode = selected[0] if selected else primary_output_mode(output_modes)
        return (
            build_single_output_preview_qimage(
                img_in,
                mask,
                mode,
                fallback_preview=fallback_preview,
            ),
            [],
        )

    entries: List[Tuple[str, QImage]] = []
    for mode in selected:
        preview = build_single_output_preview_qimage(
            img_in,
            mask,
            mode,
            fallback_preview=fallback_preview,
        )
        if preview is None or preview.isNull():
            continue
        entries.append((mode, preview))
    return _compose_multi_output_preview(entries)
