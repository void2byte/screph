"""Readable names for the pixel layer an inspector tool samples.

The stable identifier (``<layer>:<presentation>``) stays in tooltips and
exports; the visible badge names the content in the user's words.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

_CONTEXT = "ImageInspectionLayer"
_SOURCE_PRESENTATION = "source"
_LAYER_NAMES = {
    "raw": QT_TRANSLATE_NOOP("ImageInspectionLayer", "исходные пиксели"),
    "material": QT_TRANSLATE_NOOP("ImageInspectionLayer", "данные для обработки"),
    "display": QT_TRANSLATE_NOOP("ImageInspectionLayer", "как на экране"),
}


def sampled_layer_text(sampled_layer: str) -> str:
    """Return a short user label for ``layer:presentation`` or a bare id."""

    value = str(sampled_layer or "").strip() or _SOURCE_PRESENTATION
    layer, separator, presentation = value.partition(":")
    if not separator:
        layer, presentation = "", value
    presentation = presentation or _SOURCE_PRESENTATION
    if presentation == _SOURCE_PRESENTATION:
        subject = QCoreApplication.translate(_CONTEXT, "Исходное изображение")
    else:
        subject = QCoreApplication.translate(
            _CONTEXT, "Представление «{name}»"
        ).format(name=presentation)
    layer_name = _LAYER_NAMES.get(layer)
    if layer_name is None:
        return subject if not layer else f"{subject} · {layer}"
    return f"{subject} · {QCoreApplication.translate(_CONTEXT, layer_name)}"


def sampled_layer_tooltip(sampled_layer: str) -> str:
    value = str(sampled_layer or "").strip() or _SOURCE_PRESENTATION
    return QCoreApplication.translate(
        _CONTEXT, "Пиксели для анализа: {layer}"
    ).format(layer=value)
