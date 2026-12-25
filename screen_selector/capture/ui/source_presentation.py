"""Text and tooltip presentation for capture source selections."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Iterable
from PySide6.QtCore import QCoreApplication
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    normalize_media_source_specs,
)


def plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"


def format_source_selection(paths: Iterable[str]) -> tuple[str, str]:
    specs = normalize_media_source_specs(paths)
    if not specs:
        return QCoreApplication.translate(
            "CaptureSourcePanel",
            "Источник не выбран",
        ), ""
    tooltip = "\n".join(spec.path for spec in specs)
    if len(specs) == 1:
        path = Path(specs[0].path)
        return path.name or specs[0].path, tooltip
    folders = sum(1 for spec in specs if spec.kind == SOURCE_KIND_IMAGE_FOLDER)
    videos = sum(1 for spec in specs if spec.kind == SOURCE_KIND_VIDEO_FILE)
    images = sum(1 for spec in specs if spec.kind == SOURCE_KIND_IMAGE_FILE)
    # "Label: N" stays grammatical for any N in Russian without plural forms.
    # One kind needs no total beside it: "Images: 3", not "3 (img: 3)".
    if images == len(specs):
        return QCoreApplication.translate(
            "CaptureSourcePanel", "Изображений: {count}"
        ).format(count=images), tooltip
    if videos == len(specs):
        return QCoreApplication.translate(
            "CaptureSourcePanel", "Видео: {count}"
        ).format(count=videos), tooltip
    if folders == len(specs):
        return QCoreApplication.translate(
            "CaptureSourcePanel", "Папок: {count}"
        ).format(count=folders), tooltip
    parts = []
    if videos:
        parts.append(
            QCoreApplication.translate(
                "CaptureSourcePanel",
                "видео: {count}",
            ).format(count=videos)
        )
    if folders:
        parts.append(
            QCoreApplication.translate(
                "CaptureSourcePanel",
                "папок: {count}",
            ).format(count=folders)
        )
    if images:
        parts.append(
            QCoreApplication.translate(
                "CaptureSourcePanel",
                "изображений: {count}",
            ).format(count=images)
        )
    suffix = ", ".join(parts)
    if suffix:
        text = QCoreApplication.translate(
            "CaptureSourcePanel",
            "Источников: {count} ({details})",
        ).format(count=len(specs), details=suffix)
    else:
        text = QCoreApplication.translate(
            "CaptureSourcePanel",
            "Источников: {count}",
        ).format(count=len(specs))
    return text, tooltip
