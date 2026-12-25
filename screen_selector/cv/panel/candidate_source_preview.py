from __future__ import annotations

import logging
from typing import Callable, Mapping

import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


logger = logging.getLogger(__name__)

_PREVIEW_MAX_WIDTH = 440
_PREVIEW_MAX_HEIGHT = 280
_CANDIDATE_COLOR = "#ffcc00"
_ROI_COLOR = "#00d4ff"


class CandidateSourcePreviewPanel(QWidget):
    """Mode-neutral in-memory source/ROI/candidate preview surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary_label)
        self.preview_label = QLabel(self)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setFixedHeight(_PREVIEW_MAX_HEIGHT + 18)
        layout.addWidget(self.preview_label)
        self.setVisible(False)

    def set_preview(
        self,
        preview: Mapping[str, object],
        *,
        image_resolver: Callable[[str], np.ndarray | None],
    ) -> None:
        payload = dict(preview or {})
        visible = bool(
            payload.get("candidate_id")
            or payload.get("source_ref")
            or payload.get("blockers")
        )
        self.setVisible(visible)
        self.summary_label.setText(_preview_summary_text(payload))
        self.preview_label.clear()
        if not visible:
            return
        source_ref = str(payload.get("source_ref") or "").strip()
        try:
            image = image_resolver(source_ref) if source_ref else None
            pixmap = candidate_source_preview_pixmap(image, payload)
        except Exception as exc:
            logger.exception("candidate source preview failed")
            self.preview_label.setText(
                QCoreApplication.translate(
                    "CandidateSourcePreviewPanel",
                    "Candidate preview failed: {error}",
                ).format(error=str(exc))
            )
            return
        if pixmap is None:
            self.preview_label.setText(
                QCoreApplication.translate(
                    "CandidateSourcePreviewPanel",
                    "Source image is unavailable for this candidate.",
                )
            )
            return
        self.preview_label.setPixmap(pixmap)


def candidate_source_preview_pixmap(
    image: np.ndarray | None,
    preview: Mapping[str, object],
) -> QPixmap | None:
    if image is None:
        return None
    qimage = _numpy_image_to_qimage(image)
    source_pixmap = QPixmap.fromImage(qimage)
    pixmap = source_pixmap.scaled(
        _PREVIEW_MAX_WIDTH,
        _PREVIEW_MAX_HEIGHT,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    painted = QPixmap(pixmap)
    painter = QPainter(painted)
    try:
        scale_x = painted.width() / max(1, qimage.width())
        scale_y = painted.height() / max(1, qimage.height())
        _paint_bounds(
            painter,
            preview.get("roi_bounds"),
            scale_x=scale_x,
            scale_y=scale_y,
            color=_ROI_COLOR,
            dashed=True,
        )
        _paint_bounds(
            painter,
            preview.get("candidate_bounds"),
            scale_x=scale_x,
            scale_y=scale_y,
            color=_CANDIDATE_COLOR,
            dashed=False,
        )
    finally:
        painter.end()
    return painted


def _preview_summary_text(preview: Mapping[str, object]) -> str:
    blockers = ",".join(str(item) for item in preview.get("blockers") or [])
    return QCoreApplication.translate(
        "CandidateSourcePreviewPanel",
        "state={state}; candidate={candidate}; source={source}; type={type_id}; "
        "evidence={evidence}; overlay={overlay}; blockers={blockers}",
    ).format(
        state=preview.get("state") or "unknown",
        candidate=preview.get("candidate_id") or "none",
        source=preview.get("source_ref") or "none",
        type_id=preview.get("type_id") or "unknown",
        evidence=preview.get("evidence_kind") or "unknown",
        overlay=str(bool(preview.get("overlay_available"))).lower(),
        blockers=blockers or "none",
    )


def _numpy_image_to_qimage(image: np.ndarray) -> QImage:
    if not isinstance(image, np.ndarray):
        raise TypeError("Candidate source image must be a numpy array.")
    if image.dtype != np.uint8:
        raise ValueError("Candidate source preview supports only 8-bit images.")
    array = np.ascontiguousarray(image)
    if array.ndim == 2:
        qimage = QImage(
            array.data,
            int(array.shape[1]),
            int(array.shape[0]),
            int(array.strides[0]),
            QImage.Format.Format_Grayscale8,
        )
    elif array.ndim == 3 and array.shape[2] == 3:
        qimage = QImage(
            array.data,
            int(array.shape[1]),
            int(array.shape[0]),
            int(array.strides[0]),
            QImage.Format.Format_BGR888,
        )
    elif array.ndim == 3 and array.shape[2] == 4:
        qimage = QImage(
            array.data,
            int(array.shape[1]),
            int(array.shape[0]),
            int(array.strides[0]),
            QImage.Format.Format_BGRA8888,
        )
    else:
        raise ValueError("Candidate source image must be grayscale, BGR, or BGRA.")
    return qimage.copy()


def _paint_bounds(
    painter: QPainter,
    value: object,
    *,
    scale_x: float,
    scale_y: float,
    color: str,
    dashed: bool,
) -> None:
    if not isinstance(value, Mapping):
        return
    try:
        x = float(value.get("x", 0.0)) * scale_x
        y = float(value.get("y", 0.0)) * scale_y
        width = float(value.get("width", 0.0)) * scale_x
        height = float(value.get("height", 0.0)) * scale_y
    except (TypeError, ValueError):
        return
    if width <= 0 or height <= 0:
        return
    pen = QPen(QColor(color), 2)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.drawRect(QRectF(x, y, width, height))
