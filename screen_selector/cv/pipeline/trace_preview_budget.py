"""Bound diagnostic images without changing computational or result payloads."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

TRACE_PREVIEW_MAX_WIDTH = 512
TRACE_PREVIEW_MAX_HEIGHT = 320
TRACE_PREVIEW_BUDGET_BYTES = 32 * 1024 * 1024


class TracePreviewBudget:
    def __init__(self, limit_bytes: int = TRACE_PREVIEW_BUDGET_BYTES):
        self.limit_bytes = max(0, int(limit_bytes))
        self.used_bytes = 0
        self._images: dict[int, QImage | None] = {}

    def capture_entry(self, entry: dict) -> dict:
        captured = dict(entry)
        for key in ("qimg", "preview_qimg"):
            image = captured.get(key)
            if not isinstance(image, QImage) or image.isNull():
                continue
            cache_key = image.cacheKey()
            if cache_key not in self._images:
                preview = image if image.width() <= TRACE_PREVIEW_MAX_WIDTH and image.height() <= TRACE_PREVIEW_MAX_HEIGHT else image.scaled(
                    min(image.width(), TRACE_PREVIEW_MAX_WIDTH),
                    min(image.height(), TRACE_PREVIEW_MAX_HEIGHT),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                size = preview.sizeInBytes()
                if self.used_bytes + size > self.limit_bytes:
                    preview = None
                else:
                    self.used_bytes += size
                    self._images[preview.cacheKey()] = preview
                self._images[cache_key] = preview
            preview = self._images[cache_key]
            captured[key] = preview
            debug = dict(captured.get("debug") or {})
            debug.setdefault("preview_projection", {
                "source_size": list(captured["image_size"]) if isinstance(captured.get("image_size"), (list, tuple))
                else [image.width(), image.height()],
                "stored_size": [preview.width(), preview.height()] if preview is not None else None,
                "kind": "thumbnail" if preview is not None else "omitted_budget",
            })
            captured["debug"] = debug
        inspection = captured.get("inspection_preview")
        if isinstance(inspection, dict):
            captured["inspection_preview"] = self.capture_entry(inspection)
        for key in ("input_payloads", "output_payloads", "trace", "edge_payloads", "nested_runs"):
            if isinstance(captured.get(key), list):
                captured[key] = [self.capture_entry(item) if isinstance(item, dict) else item for item in captured[key]]
        return captured


class PreviewTrace(list):
    """The runtime's diagnostic trace, sharing one budget with edge previews."""

    def __init__(self, budget: TracePreviewBudget | None = None):
        super().__init__()
        self.preview_budget = budget if budget is not None else TracePreviewBudget()

    def append(self, entry: dict) -> None:
        super().append(self.preview_budget.capture_entry(entry))


class PreviewEntries(dict):
    def __init__(self, budget: TracePreviewBudget):
        super().__init__()
        self.preview_budget = budget

    def __setitem__(self, key: str, entry: dict) -> None:
        super().__setitem__(key, self.preview_budget.capture_entry(entry))
