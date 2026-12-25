"""Presentation of the accepted CV mask in its two real UI owners.

This is deliberately a tour-only view helper.  It never changes the computed
mask or manufactures a preview: the processing panel owns the immediate preview and
the InfoPanel owns the persisted image-series thumbnail.
"""
from __future__ import annotations

from hashlib import sha256

import numpy as np

from PySide6.QtWidgets import QLabel, QWidget

from .visibility import input_point, reveal_target


def _has_pixels(label: QLabel) -> bool:
    pixmap = label.pixmap()
    return pixmap is not None and not pixmap.isNull()


def _current_mask_preview(panel) -> QLabel:
    preview = getattr(panel, "preview", None)
    mask = getattr(panel, "last_mask", None)
    if not isinstance(preview, QLabel):
        raise RuntimeError("CVPanel.preview недоступен для показа маски")
    if not isinstance(mask, np.ndarray) or mask.ndim != 2 or not np.count_nonzero(mask):
        raise RuntimeError("CVPanel не содержит принятую непустую маску")
    receipt_getter = getattr(panel, "current_result_receipt", None)
    receipt = receipt_getter() if callable(receipt_getter) else None
    if receipt is None or getattr(receipt, "method_id", "") != "Edges":
        raise RuntimeError("CVPanel не подтвердил актуальный результат Edges для показа")
    if getattr(receipt, "mask_digest", "") != sha256(np.ascontiguousarray(mask).tobytes()).hexdigest():
        raise RuntimeError("CVPanel.preview не относится к текущей принятой маске")
    if not _has_pixels(preview):
        raise RuntimeError("CVPanel.preview не отрисовал принятую маску")
    return preview


def _mask_tile(selector, cv_run_id: str) -> QWidget | None:
    """Find the persisted mask tile for one CV run, not just any thumbnail."""
    info = getattr(selector, "info_panel_widget", None)
    image_series = getattr(info, "image_series", None)
    if image_series is None:
        return None
    for tile in image_series.findChildren(QWidget, "InfoPanelOutputTile"):
        data = getattr(tile, "_output_data", {})
        if (
            str(data.get("cv_run_id") or "").strip() == cv_run_id
            and str(data.get("kind") or "").strip().lower() == "mask"
        ):
            return tile
    return None


def _tile_preview(tile: QWidget) -> QLabel | None:
    preview = getattr(tile, "_preview_label", None)
    return preview if isinstance(preview, QLabel) and _has_pixels(preview) else None


class MaskFocus:
    """Paced, cancellable cursor focus for GT-030/GT-031 mask results."""

    def __init__(self, tour):
        self.t = tour

    def cv_panel(self):
        """Scroll the actual lower processing panel to its rendered current mask."""
        if self.t.cancel_requested:
            return
        preview = _current_mask_preview(self.t.panel)
        yield from reveal_target(self.t, preview)
        input_point(preview, self.t.host)
        yield from self.t._point(preview)
        yield self.t._settle(self.t.timing.result_hold)

    def info_panel(self, cv_run_id: str):
        """Show the exact persisted mask thumbnail in the right InfoPanel."""
        if self.t.cancel_requested:
            return
        run_id = str(cv_run_id or "").strip()
        if not run_id:
            raise RuntimeError("Для показа InfoPanel нужен cv_run_id принятой маски")
        panel = getattr(self.t.selector, "info_dock_tabs", None)
        if panel is None:
            raise RuntimeError("Правая InfoPanel отсутствует")
        panel.show_information()
        yield self.t._wait(
            lambda: _tile_preview(_mask_tile(self.t.selector, run_id)) is not None,
            "InfoPanel не показала сохранённую маску текущего CV run",
            10,
        )
        tile = _mask_tile(self.t.selector, run_id)
        preview = _tile_preview(tile) if tile is not None else None
        if preview is None:
            raise RuntimeError("Не найдена видимая миниатюра mask в InfoPanel")
        yield from reveal_target(self.t, preview)
        input_point(preview, self.t.host)
        yield from self.t._point(preview)
        yield self.t._settle(self.t.timing.result_hold)

    def present(self, cv_run_id: str):
        """Keep both previews unobscured while the existing cursor animates to them."""
        yield from self.cv_panel()
        if self.t.cancel_requested:
            return
        yield from self.info_panel(cv_run_id)
