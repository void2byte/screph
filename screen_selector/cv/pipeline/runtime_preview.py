from __future__ import annotations

"""Shared extraction of image previews published by pipeline runtimes."""

from typing import Any, Mapping

from PySide6.QtGui import QImage


def runtime_preview_image(entry: Mapping[str, Any] | None) -> QImage | None:
    """Return the first visual payload from a runtime entry without mutating it."""
    if not isinstance(entry, Mapping):
        return None
    direct = entry.get("qimg")
    if isinstance(direct, QImage) and not direct.isNull():
        return direct
    for collection_name in (("output_payloads",) if "output_payloads" in entry else ("input_payloads",)):
        for payload in entry.get(collection_name) or ():
            if not isinstance(payload, Mapping):
                continue
            preview = payload.get("preview_qimg")
            if isinstance(preview, QImage) and not preview.isNull():
                return preview
    return None


__all__ = ["runtime_preview_image"]
