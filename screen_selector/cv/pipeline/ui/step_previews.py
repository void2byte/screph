from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..registry import get_step_descriptors_from_registry, get_step_title
from .descriptor_presenter import build_descriptor_tooltip, format_descriptor_io_signature, format_family_label

logger = logging.getLogger(__name__)


class StepPreviewsPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._step_preview_items: List[tuple[QLabel, QImage]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        self.title = QLabel(self.tr("Превью шагов"), self)
        root.addWidget(self.title)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget(self.scroll)
        self.layout = QVBoxLayout(self.body)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(8)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)

    def set_trace(self, trace: Any) -> None:
        if not isinstance(trace, list) or not trace:
            self.clear()
            return
        self._set_step_previews(trace)

    def clear(self) -> None:
        self._step_preview_items = []
        while self.layout.count():
            item = self.layout.takeAt(0)
            w = item.widget()
            if w is not None:
                try:
                    w.deleteLater()
                except Exception as exc:
                    logger.debug("Step previews: failed to delete preview widget during clear", exc_info=exc)

    def _set_step_previews(self, trace: List[Dict[str, Any]]) -> None:
        self.clear()
        for entry in trace:
            if not isinstance(entry, dict):
                continue
            qimg = entry.get("qimg")
            if qimg is None or not isinstance(qimg, QImage) or qimg.isNull():
                continue

            idx = entry.get("idx")
            step_type = str(entry.get("type") or "")
            family = str(entry.get("family") or "")
            io_signature = str(entry.get("io") or "")
            compat_warnings = list(entry.get("compat_warnings") or [])
            compat_adapters = list(entry.get("compat_adapters") or [])
            ms = entry.get("ms")
            mask_cov = entry.get("mask_cov")
            title = get_step_title(step_type) if step_type else step_type
            descriptor = get_step_descriptors_from_registry().get(step_type)
            cov_text = ""
            if mask_cov is not None:
                try:
                    cov_text = f"  •  mask {int(float(mask_cov) * 100)}%"
                except Exception as exc:
                    logger.debug(
                        "Step previews: failed to format mask coverage step_type=%s value=%s",
                        step_type,
                        mask_cov,
                        exc_info=exc,
                    )
                    cov_text = ""

            card = QWidget(self.body)
            card.setStyleSheet(
                """
                QWidget {
                    background-color: rgba(30, 30, 32, 210);
                    border: 1px solid rgba(70, 70, 73, 220);
                    border-radius: 8px;
                }
                """
            )
            v = QVBoxLayout(card)
            v.setContentsMargins(8, 8, 8, 8)
            v.setSpacing(6)

            header = QLabel(card)
            header.setText(
                f"{idx}. {title}"
                + (f"  •  {ms} ms" if ms is not None else "")
                + cov_text
            )
            header.setStyleSheet("QLabel { color: rgba(220, 220, 220, 230); }")
            v.addWidget(header)

            if descriptor is not None or family or io_signature:
                meta = QLabel(card)
                meta_parts = []
                if descriptor is not None:
                    try:
                        meta_parts.append(format_family_label(getattr(descriptor, "family", "")))
                        meta_parts.append(format_descriptor_io_signature(descriptor, compact=True))
                    except Exception as exc:
                        logger.debug(
                            "Step previews: failed to build descriptor meta step_type=%s",
                            step_type,
                            exc_info=exc,
                        )
                        meta_parts = []
                if not meta_parts:
                    if family:
                        meta_parts.append(format_family_label(family))
                    if io_signature:
                        meta_parts.append(io_signature)
                meta.setText("  |  ".join(meta_parts))
                meta.setWordWrap(True)
                meta.setStyleSheet("QLabel { color: rgba(180, 190, 205, 170); }")
                v.addWidget(meta)

            if compat_warnings or compat_adapters:
                status = QLabel(card)
                status_parts = []
                if compat_warnings:
                    status_parts.append("warnings: " + "; ".join(compat_warnings))
                if compat_adapters:
                    status_parts.append("adapters: " + "; ".join(compat_adapters))
                status.setText("  |  ".join(status_parts))
                status.setWordWrap(True)
                status.setStyleSheet("QLabel { color: rgba(255, 204, 128, 190); }")
                v.addWidget(status)

            if descriptor is not None:
                try:
                    card.setToolTip(build_descriptor_tooltip(descriptor))
                except Exception as exc:
                    logger.debug(
                        "Step previews: failed to set descriptor tooltip step_type=%s",
                        step_type,
                        exc_info=exc,
                    )

            img_lbl = QLabel(card)
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setStyleSheet("QLabel { background: transparent; }")
            v.addWidget(img_lbl)

            self.layout.addWidget(card)
            self._step_preview_items.append((img_lbl, qimg))

        self._rescale_step_previews()

    def _rescale_step_previews(self) -> None:
        if not self._step_preview_items:
            return
        try:
            target_w = int(self.scroll.viewport().width() - 16)
        except Exception as exc:
            logger.debug("Step previews: failed to read viewport width for rescale", exc_info=exc)
            target_w = 360
        target_w = max(160, target_w)
        for lbl, qimg in list(self._step_preview_items):
            try:
                pm = QPixmap.fromImage(qimg)
                if not pm.isNull():
                    lbl.setPixmap(
                        pm.scaled(
                            target_w,
                            target_w,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
            except Exception as exc:
                logger.debug("Step previews: failed to rescale preview image", exc_info=exc)
                continue

    def resizeEvent(self, event) -> None:
        try:
            super().resizeEvent(event)
        finally:
            self._rescale_step_previews()
