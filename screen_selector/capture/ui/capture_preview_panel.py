"""Detached preview window for capture sources and playback frames."""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCloseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from screen_selector.shared.translation import TranslationManager
from ui_common.palette import make_secondary


class _ScaledPreviewLabel(QLabel):
    """Preview surface that scales the current pixmap to the available size."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pixmap: Optional[QPixmap] = None
        self._placeholder = ""
        self._loading_message = ""
        self._loading_phase = 0
        self._display_dirty = True
        self._action_cv_candidate_overlay: dict[str, Any] = {}
        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(160)
        self._loading_timer.timeout.connect(self._advance_loading_phase)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setWordWrap(True)
        self.setStyleSheet(
            "QLabel {"
            " border: 1px solid palette(mid);"
            " border-radius: 8px;"
            " background: palette(base);"
            " color: palette(text);"
            " padding: 12px;"
            "}"
        )

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self._loading_message = ""
        self._pixmap = None
        self._action_cv_candidate_overlay = {}
        self._sync_loading_timer()
        self.setPixmap(QPixmap())
        self.setText(text)
        self._display_dirty = False

    def set_preview(self, pixmap: Optional[QPixmap]) -> None:
        self._pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        self._loading_message = ""
        self._sync_loading_timer()
        self._update_display()

    def set_loading(self, text: str, *, keep_current: bool = True) -> None:
        self._loading_message = str(text or "").strip()
        self._action_cv_candidate_overlay = {}
        if not keep_current or self._pixmap is None or self._pixmap.isNull():
            self._pixmap = None
            self._placeholder = self._loading_message
        self._sync_loading_timer()
        self._update_display()
        self.update()

    def set_action_cv_candidate_overlay(self, overlay: object | None) -> None:
        candidate = (
            dict(overlay) if isinstance(overlay, dict) and not self._loading_message else {}
        )
        if candidate == self._action_cv_candidate_overlay:
            return
        self._action_cv_candidate_overlay = candidate
        self._update_display()

    def has_preview(self) -> bool:
        return self._pixmap is not None and not self._pixmap.isNull()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_display()

    def _update_display(self) -> None:
        # Frame and overlay updates in one GUI turn share a single render.
        # A hidden preview retains only its latest source and renders on show.
        self._display_dirty = True
        self.update()

    def _render_preview(self) -> None:
        self._display_dirty = False
        if self._pixmap is None or self._pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self._loading_message or self._placeholder)
            return
        scaled = self._pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._draw_action_cv_candidate_overlay(scaled)
        self.setText("")
        self.setPixmap(scaled)

    def _advance_loading_phase(self) -> None:
        self._loading_phase = (self._loading_phase + 1) % 12
        self.update()

    def _sync_loading_timer(self) -> None:
        if self._loading_message and self.isVisible():
            if not self._loading_timer.isActive():
                self._loading_timer.start()
            return
        if self._loading_timer.isActive():
            self._loading_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_loading_timer()

    def hideEvent(self, event) -> None:
        self._loading_timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        if self._display_dirty:
            self._render_preview()
        super().paintEvent(event)
        if not self._loading_message:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._pixmap is not None and not self._pixmap.isNull():
            self._draw_loading_overlay(painter)
        else:
            self._draw_loading_skeleton(painter)
        painter.end()

    def _draw_loading_overlay(self, painter: QPainter) -> None:
        overlay = QColor("#020617")
        overlay.setAlpha(120)
        painter.fillRect(self.rect(), overlay)
        width = min(float(self.width()) - 28.0, 360.0)
        box_rect = QRectF(
            (float(self.width()) - width) / 2.0,
            float(self.height()) - 58.0,
            width,
            36.0,
        )
        self._draw_loading_box(painter, box_rect)

    def _draw_loading_skeleton(self, painter: QPainter) -> None:
        frame_rect = QRectF(
            24.0,
            24.0,
            max(40.0, float(self.width()) - 48.0),
            max(34.0, float(self.height()) - 72.0),
        )
        fill = QColor("#111827")
        fill.setAlpha(210)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor("#334155"), 1.0))
        painter.drawRoundedRect(frame_rect, 6.0, 6.0)

        stripe_color = QColor("#1d4ed8")
        stripe_color.setAlpha(48)
        painter.setPen(QPen(stripe_color, 2.0))
        offset = (self._loading_phase * 5) % 24
        x = frame_rect.left() - frame_rect.height() + offset
        while x < frame_rect.right():
            painter.drawLine(
                QPointF(x, frame_rect.bottom()),
                QPointF(x + frame_rect.height(), frame_rect.top()),
            )
            x += 24.0

        width = min(frame_rect.width() - 24.0, 360.0)
        box_rect = QRectF(
            frame_rect.center().x() - width / 2.0,
            frame_rect.center().y() - 18.0,
            width,
            36.0,
        )
        self._draw_loading_box(painter, box_rect)

    def _draw_loading_box(self, painter: QPainter, box_rect: QRectF) -> None:
        background = QColor("#0f172a")
        background.setAlpha(230)
        painter.setPen(QPen(QColor("#38bdf8"), 1.0))
        painter.setBrush(background)
        painter.drawRoundedRect(box_rect, 6.0, 6.0)

        dot_y = box_rect.center().y()
        dot_x = box_rect.left() + 17.0
        for index in range(3):
            color = QColor("#93c5fd")
            color.setAlpha(90 + 55 * ((self._loading_phase + index) % 3))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(dot_x + index * 8.0, dot_y), 2.6, 2.6)

        painter.setPen(QColor("#e2e8f0"))
        text_rect = box_rect.adjusted(42.0, 0.0, -10.0, 0.0)
        message = painter.fontMetrics().elidedText(
            self._loading_message,
            Qt.TextElideMode.ElideRight,
            max(1, int(text_rect.width())),
        )
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            message,
        )

    def _draw_action_cv_candidate_overlay(self, scaled: QPixmap) -> None:
        bbox = _candidate_bbox(self._action_cv_candidate_overlay)
        if not bbox or self._pixmap is None or self._pixmap.isNull():
            return
        scale_x = scaled.width() / max(1.0, float(self._pixmap.width()))
        scale_y = scaled.height() / max(1.0, float(self._pixmap.height()))
        rect = QRectF(
            float(bbox["x"]) * scale_x,
            float(bbox["y"]) * scale_y,
            float(bbox["width"]) * scale_x,
            float(bbox["height"]) * scale_y,
        )
        if rect.width() <= 1.0 or rect.height() <= 1.0:
            return
        color = QColor(str(self._action_cv_candidate_overlay.get("color") or "#38bdf8"))
        if not color.isValid():
            color = QColor("#38bdf8")
        fill = QColor(color)
        fill.setAlpha(42)
        pen_color = QColor(color)
        pen_color.setAlpha(245)
        painter = QPainter(scaled)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(pen_color, 2.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 4.0, 4.0)
        corner = max(5.0, min(rect.width(), rect.height()) * 0.18)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(rect.topLeft(), rect.topLeft() + QPointF(corner, 0.0))
        painter.drawLine(rect.topLeft(), rect.topLeft() + QPointF(0.0, corner))
        painter.drawLine(rect.topRight(), rect.topRight() + QPointF(-corner, 0.0))
        painter.drawLine(rect.topRight(), rect.topRight() + QPointF(0.0, corner))
        painter.drawLine(rect.bottomLeft(), rect.bottomLeft() + QPointF(corner, 0.0))
        painter.drawLine(rect.bottomLeft(), rect.bottomLeft() + QPointF(0.0, -corner))
        painter.drawLine(
            rect.bottomRight(),
            rect.bottomRight() + QPointF(-corner, 0.0),
        )
        painter.drawLine(
            rect.bottomRight(),
            rect.bottomRight() + QPointF(0.0, -corner),
        )
        painter.end()


class CapturePreviewPanel(QWidget):
    """Standalone preview window that can be opened on demand."""

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.preview_label: Optional[_ScaledPreviewLabel] = None
        self.status_label: Optional[QLabel] = None
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(960, 640)
        self._setup_ui()
        self.retranslate_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.preview_label = _ScaledPreviewLabel(self)
        layout.addWidget(self.preview_label, 1)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        make_secondary(self.status_label)
        layout.addWidget(self.status_label)

    def show_preview_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.hide()
        event.accept()

    def set_preview(self, pixmap: Optional[QPixmap]) -> None:
        if self.preview_label:
            self.preview_label.set_preview(pixmap)

    def set_action_cv_candidate_overlay(self, overlay: object | None) -> None:
        if self.preview_label:
            self.preview_label.set_action_cv_candidate_overlay(overlay)

    def clear_preview(self, text: Optional[str] = None) -> None:
        if self.preview_label:
            self.preview_label.set_placeholder(
                text or self.tr("Выберите источник или начните запись")
            )

    def show_loading(self, text: str, *, keep_current: bool = True) -> None:
        if self.preview_label:
            self.preview_label.set_loading(text, keep_current=keep_current)

    def set_status(self, text: str) -> None:
        if self.status_label:
            self.status_label.setText(text)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Превью захвата"))
        if self.preview_label and not self.preview_label.has_preview():
            self.clear_preview()
        if self.status_label and not self.status_label.text():
            self.status_label.setText(self.tr("Источник не активен"))


def _candidate_bbox(overlay: dict[str, Any]) -> dict[str, int]:
    raw = overlay.get("primary_candidate_bbox") or overlay.get("bbox")
    if not isinstance(raw, dict):
        return {}
    try:
        x = int(round(float(raw.get("x", raw.get("left", 0)) or 0)))
        y = int(round(float(raw.get("y", raw.get("top", 0)) or 0)))
        width = (
            int(round(float(raw.get("width") or 0)))
            if raw.get("width") is not None
            else int(round(float(raw.get("w") or 0)))
        )
        height = (
            int(round(float(raw.get("height") or 0)))
            if raw.get("height") is not None
            else int(round(float(raw.get("h") or 0)))
        )
    except (TypeError, ValueError):
        return {}
    if width <= 0 or height <= 0:
        return {}
    return {
        "x": max(0, x),
        "y": max(0, y),
        "width": max(1, width),
        "height": max(1, height),
    }
