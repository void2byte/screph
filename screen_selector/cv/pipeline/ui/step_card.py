from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ui_common.palette import SECONDARY_TEXT, set_secondary_style_sheet

from ..models import StepSpec
from ..registry import get_step_descriptors_from_registry, get_step_title
from ..runtime_preview import runtime_preview_image
from .descriptor_presenter import format_descriptor_io_signature
from .contour_measurements import contour_measurements, contour_summary

if TYPE_CHECKING:
    from .editor_widget import PipelineEditor


logger = logging.getLogger(__name__)


_FLOW_KIND_COLORS = {
    "image": QColor(100, 170, 255),
    "mask": QColor(96, 214, 134),
    "contours": QColor(255, 159, 92),
    "detections": QColor(244, 110, 122),
    "elements": QColor(169, 120, 255),
    "text": QColor(255, 205, 96),
}


class _LinearFlowLink(QWidget):
    """A compact directional connector between two cards in the linear editor."""

    def __init__(self, payload_kind: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._payload_kind = str(payload_kind or "data").strip().lower()
        self.setFixedHeight(26)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAccessibleName(self.tr('Поток данных: {0}').format(self._payload_kind.upper()))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            color = QColor(_FLOW_KIND_COLORS.get(self._payload_kind, QColor(145, 164, 190)))
            center_x = float(self.width()) / 2.0
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 58), 5.0))
            painter.drawLine(int(center_x), 2, int(center_x), 19)
            painter.setPen(QPen(color, 1.8))
            painter.drawLine(int(center_x), 3, int(center_x), 17)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(int(center_x - 3), 1, 6, 6)
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(center_x - 4, 16),
                        QPointF(center_x + 4, 16),
                        QPointF(center_x, 22),
                    ]
                )
            )
            badge_text = self._payload_kind[:5].upper()
            badge_rect = self.rect().adjusted(int(center_x) + 12, 4, -12, -4)
            if badge_rect.width() > 42:
                badge_rect.setWidth(min(64, badge_rect.width()))
                badge_color = self.palette().color(QPalette.ColorRole.Base)
                badge_color.setAlpha(230)
                painter.setBrush(badge_color)
                painter.drawRoundedRect(badge_rect, 8, 8)
                painter.setPen(self.palette().color(QPalette.ColorRole.Text))
                font = painter.font()
                font.setBold(True)
                font.setPointSize(max(font.pointSize() - 1, 8))
                painter.setFont(font)
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
        finally:
            painter.end()


def _primary_output_kind(descriptor: object | None) -> str:
    for port in tuple(getattr(descriptor, "outputs", ()) or ()):
        kind_value = getattr(port, "kind", "")
        kind = str(getattr(kind_value, "value", kind_value) or "").strip()
        if kind:
            return kind
    return "data"


class StepCardWidget(QWidget):
    def __init__(
        self,
        editor: "PipelineEditor",
        step: StepSpec,
        collapsed: bool,
        stage_number: int = 1,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("StepCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._editor = editor
        self._step_id = str(step.id)
        self._step_type = str(step.type or "")
        self._selected = False
        self._is_last = False
        self._issue_text = ""
        self._warning_text = ""
        self._runtime_preview: QImage | None = None
        self._stage_number = max(1, int(stage_number or 1))
        cv_mode = getattr(getattr(editor, "get_spec", lambda: None)(), "cv_mode", "general")

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        header = QGridLayout()
        self._header = header
        self._compact_header = False
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        root.addLayout(header)

        self.handle_lbl = QLabel(f"{self._stage_number:02d}", self)
        self.handle_lbl.setObjectName("StepNumber")
        self.handle_lbl.setFixedWidth(28)
        self.handle_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.handle_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(self.handle_lbl, 0, 0)

        self.enabled_chk = QCheckBox(self)
        self.enabled_chk.setChecked(bool(getattr(step, "enabled", True)))
        self.enabled_chk.setObjectName("StepEnabledCheckBox")
        self.enabled_chk.setAccessibleName(self.tr("Состояние шага"))
        self.enabled_chk.setToolTip(self.tr("Включить или отключить этот шаг"))
        self.enabled_chk.toggled.connect(self._on_enabled_toggled)
        header.addWidget(self.enabled_chk, 0, 1)

        title = get_step_title(self._step_type, cv_mode=cv_mode)
        self.title_lbl = QLabel(title, self)
        self.title_lbl.setObjectName("StepTitle")
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.title_lbl.setWordWrap(True)
        title_font = QFont(self.title_lbl.font())
        title_font.setBold(True)
        self.title_lbl.setFont(title_font)
        self.title_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(self.title_lbl, 0, 2)
        header.setColumnStretch(2, 1)

        self.settings_btn = QPushButton(self.tr("Параметры"), self)
        self.settings_btn.setObjectName("StepSettingsButton")
        self.settings_btn.setAccessibleName(self.tr("Параметры шага"))
        self.settings_btn.setToolTip(self.tr("Изменить параметры шага"))
        self.settings_btn.clicked.connect(self._on_settings_clicked)
        header.addWidget(self.settings_btn, 0, 3)

        descriptor = get_step_descriptors_from_registry(cv_mode=cv_mode).get(self._step_type)
        self._method_available = descriptor is not None
        self.enabled_chk.setEnabled(self._method_available)
        self.settings_btn.setEnabled(self._method_available)
        io_signature = ""
        if descriptor is not None:
            try:
                io_signature = format_descriptor_io_signature(descriptor, compact=True)
            except Exception as exc:
                logger.debug(
                    "Pipeline step card: failed to format descriptor IO signature step_type=%s",
                    self._step_type,
                    exc_info=exc,
                )
                io_signature = ""

        self.io_lbl = QLabel(io_signature, self)
        self.io_lbl.setObjectName("StepIO")
        self.io_lbl.setWordWrap(True)
        self.io_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.io_lbl.setVisible(bool(io_signature))
        root.addWidget(self.io_lbl)
        if io_signature:
            try:
                self.setToolTip(io_signature)
            except Exception as exc:
                logger.debug(
                    "Pipeline step card: failed to set IO tooltip step_id=%s",
                    self._step_id,
                    exc_info=exc,
                )

        self.issue_lbl = QLabel("", self)
        self.issue_lbl.setObjectName("StepIssue")
        self.issue_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.issue_lbl.setWordWrap(True)
        self.issue_lbl.setVisible(False)
        root.addWidget(self.issue_lbl)

        self.warning_lbl = QLabel("", self)
        self.warning_lbl.setObjectName("StepWarning")
        self.warning_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.warning_lbl.setWordWrap(True)
        self.warning_lbl.setVisible(False)
        root.addWidget(self.warning_lbl)

        self.state_lbl = QLabel(self)
        self.state_lbl.setObjectName("StepState")
        self.state_lbl.setWordWrap(True)
        self.state_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        root.addWidget(self.state_lbl)

        self.preview_label = QLabel(self)
        self.preview_label.setObjectName("StepRuntimePreview")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(108)
        self.preview_label.setMaximumHeight(150)
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)
        self._runtime_contour_measurements = None
        self.preview_summary = QLabel(self)
        self.preview_summary.setObjectName("StepRuntimeContourSummary")
        self.preview_summary.setWordWrap(True)
        self.preview_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_summary.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.preview_summary.hide()
        root.addWidget(self.preview_summary)

        self.flow_link = _LinearFlowLink(_primary_output_kind(descriptor), self)
        self.flow_link.setObjectName("FlowLink")
        root.addWidget(self.flow_link)

        self._update_style()

    def retranslate_ui(self) -> None:
        self.enabled_chk.setAccessibleName(self.tr("Состояние шага"))
        self.enabled_chk.setToolTip(self.tr("Включить или отключить этот шаг"))
        self.settings_btn.setText(self.tr("Параметры"))
        self.settings_btn.setAccessibleName(self.tr("Параметры шага"))
        self.settings_btn.setToolTip(self.tr("Изменить параметры шага"))
        self.set_issue_text(self._issue_text)
        self._update_state_label()
        self._update_preview_summary()

    def prepare_for_width(self, width: int) -> None:
        margins = self.layout().contentsMargins()
        full_width = (
            self.handle_lbl.width()
            + self.enabled_chk.sizeHint().width()
            + self.title_lbl.minimumSizeHint().width()
            + self.settings_btn.sizeHint().width()
            + 3 * self._header.spacing() + margins.left() + margins.right() + 2
        )
        compact = width < full_width
        if compact == self._compact_header:
            return
        self._compact_header = compact
        self._header.removeWidget(self.title_lbl)
        self._header.removeWidget(self.settings_btn)
        self._header.addWidget(self.title_lbl, 0, 2, 1, 2 if compact else 1)
        if compact:
            self._header.addWidget(self.settings_btn, 1, 0, 1, 4, Qt.AlignmentFlag.AlignRight)
        else:
            self._header.addWidget(self.settings_btn, 0, 3)
        self.layout().invalidate()

    def mousePressEvent(self, event) -> None:
        try:
            self._editor._select_step_id(self._step_id)
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to select step on click step_id=%s",
                self._step_id,
                exc_info=exc,
            )
        try:
            event.accept()
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to accept click event step_id=%s",
                self._step_id,
                exc_info=exc,
            )

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._update_style()

    def set_is_last(self, is_last: bool) -> None:
        self._is_last = bool(is_last)
        try:
            self.flow_link.setVisible(not self._is_last)
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to update flow-link visibility step_id=%s",
                self._step_id,
                exc_info=exc,
            )

    def set_issue_text(self, text: str) -> None:
        self._issue_text = str(text or "").strip()
        try:
            self.issue_lbl.setText(
                self.tr("Ошибка: {message}").format(message=self._issue_text.splitlines()[0])
                if self._issue_text else ""
            )
            self.issue_lbl.setToolTip(self._issue_text)
            self.issue_lbl.setVisible(bool(self._issue_text))
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to update issue text step_id=%s",
                self._step_id,
                exc_info=exc,
            )
        self._update_style()

    def set_warning_text(self, text: str) -> None:
        self._warning_text = str(text or "").strip()
        try:
            self.warning_lbl.setText(next(iter(self._warning_text.splitlines()), ""))
            self.warning_lbl.setToolTip(self._warning_text)
            self.warning_lbl.setVisible(bool(self._warning_text))
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to update warning text step_id=%s",
                self._step_id,
                exc_info=exc,
            )
        self._update_style()

    def set_runtime_preview(self, entry: object | None, *, visible: bool) -> None:
        image = runtime_preview_image(entry if isinstance(entry, dict) else None)
        self._runtime_preview = image.copy() if image is not None and bool(visible) else None
        self.preview_label.setVisible(self._runtime_preview is not None)
        self._runtime_contour_measurements = next((table for payload in entry.get("output_payloads", ())
            if isinstance(payload, dict) and payload.get("available") is not False
            and (table := contour_measurements(payload.get("table"))) is not None), None) if isinstance(entry, dict) and visible else None
        self._update_preview_summary()
        self._render_runtime_preview()

    def _update_preview_summary(self) -> None:
        value = self._runtime_contour_measurements
        self.preview_summary.setText(contour_summary(value) if value is not None else "")
        self.preview_summary.setVisible(value is not None)

    def _render_runtime_preview(self) -> None:
        image = self._runtime_preview
        if image is None:
            self.preview_label.setPixmap(QPixmap())
            return
        target_width = max(self.width() - 26, 150)
        target_height = max(self.preview_label.height() - 8, 96)
        pixmap = QPixmap.fromImage(image)
        self.preview_label.setPixmap(
            pixmap.scaled(
                target_width,
                target_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _on_settings_clicked(self) -> None:
        try:
            self._editor.toggle_step_settings_window(self._step_id)
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to toggle settings window step_id=%s",
                self._step_id,
                exc_info=exc,
            )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._render_runtime_preview()

    def _on_enabled_toggled(self, checked: bool) -> None:
        try:
            self._editor._on_step_enabled_changed(self._step_id, bool(checked))
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to propagate enabled toggle step_id=%s",
                self._step_id,
                exc_info=exc,
            )
        self._update_style()

    def _update_state_label(self) -> None:
        enabled = self.enabled_chk.isChecked()
        self.state_lbl.setText(
            self.tr("Метод недоступен · параметры сохранены") if not self._method_available
            else self.tr("Включён") if enabled else self.tr("Отключён")
        )
        self.state_lbl.setAccessibleName(self.state_lbl.text())
        self.state_lbl.setVisible(not enabled or not self._method_available)

    def _update_style(self) -> None:
        enabled = self.enabled_chk.isChecked()
        self._update_state_label()
        if self._selected:
            bg = "palette(alternate-base)"
            border = "palette(highlight)"
            accent = "palette(highlight)"
        else:
            bg = "palette(window)"
            border = "palette(mid)"
            accent = "palette(mid)"
        if self._issue_text or self._warning_text:
            issue_accent = "palette(highlight)"
        else:
            issue_accent = accent
        fg = "palette(window-text)" if enabled else SECONDARY_TEXT
        set_secondary_style_sheet(
            self,
            f"""
            QWidget#StepCard {{
                background-color: {bg};
                border: 1px solid {border};
                border-left: 3px solid {issue_accent};
                border-radius: 8px;
            }}
            QLabel {{
                color: {fg};
            }}
            QLabel#StepNumber {{
                color: palette(highlight);
                font-weight: 700;
            }}
            QLabel#StepTitle {{
                font-weight: 700;
            }}
            QLabel#StepIO {{
                color: {SECONDARY_TEXT};
            }}
            QLabel#StepIssue {{
                color: palette(text);
                font-weight: 700;
            }}
            QLabel#StepWarning {{
                color: palette(highlight);
            }}
            QLabel#StepState {{
                color: palette(highlight);
                font-weight: 700;
            }}
            QLabel#StepRuntimePreview {{
                background: palette(base);
                border: 1px solid palette(mid);
                border-radius: 6px;
            }}
            """
        )
