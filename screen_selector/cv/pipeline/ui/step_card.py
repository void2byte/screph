from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..models import StepSpec
from ..registry import get_step_descriptors_from_registry, get_step_title
from .descriptor_presenter import format_descriptor_io_signature

if TYPE_CHECKING:
    from .editor_widget import PipelineEditor


logger = logging.getLogger(__name__)


class StepCardWidget(QWidget):
    def __init__(
        self,
        editor: "PipelineEditor",
        step: StepSpec,
        collapsed: bool,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("StepCard")
        self._editor = editor
        self._step_id = str(step.id)
        self._step_type = str(step.type or "")
        self._selected = False
        self._is_last = False
        self._issue_text = ""
        self._warning_text = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        root.addLayout(header)

        self.handle_lbl = QLabel("::", self)
        self.handle_lbl.setFixedWidth(16)
        self.handle_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.handle_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(self.handle_lbl)

        self.enabled_chk = QCheckBox(self)
        self.enabled_chk.setChecked(bool(getattr(step, "enabled", True)))
        self.enabled_chk.toggled.connect(self._on_enabled_toggled)
        header.addWidget(self.enabled_chk)

        title = get_step_title(self._step_type)
        self.title_lbl = QLabel(title, self)
        self.title_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(self.title_lbl, 1)

        self.settings_btn = QPushButton("...", self)
        self.settings_btn.setFixedWidth(32)
        self.settings_btn.clicked.connect(self._on_settings_clicked)
        header.addWidget(self.settings_btn)

        descriptor = get_step_descriptors_from_registry().get(self._step_type)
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

        self.flow_hint = QLabel("v", self)
        self.flow_hint.setObjectName("FlowHint")
        self.flow_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.flow_hint.setFixedHeight(14)
        root.addWidget(self.flow_hint)

        self._update_style()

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
            self.flow_hint.setVisible(not self._is_last)
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to update flow-hint visibility step_id=%s",
                self._step_id,
                exc_info=exc,
            )

    def set_issue_text(self, text: str) -> None:
        self._issue_text = str(text or "").strip()
        try:
            self.issue_lbl.setText(self._issue_text)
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
            self.warning_lbl.setText(self._warning_text)
            self.warning_lbl.setVisible(bool(self._warning_text))
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to update warning text step_id=%s",
                self._step_id,
                exc_info=exc,
            )
        self._update_style()

    def _on_settings_clicked(self) -> None:
        try:
            self._editor.toggle_step_settings_window(self._step_id)
        except Exception as exc:
            logger.debug(
                "Pipeline step card: failed to toggle settings window step_id=%s",
                self._step_id,
                exc_info=exc,
            )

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

    def _update_style(self) -> None:
        enabled = self.enabled_chk.isChecked()
        if self._selected:
            bg = "rgba(48, 48, 52, 220)"
            border = "rgba(120, 160, 255, 170)"
            accent = "rgba(120, 160, 255, 170)"
        else:
            bg = "rgba(36, 36, 39, 195)"
            border = "rgba(95, 95, 100, 150)"
            accent = "rgba(120, 160, 255, 70)"
        if self._issue_text:
            issue_accent = "rgba(255, 125, 125, 170)"
        elif self._warning_text:
            issue_accent = "rgba(255, 196, 107, 170)"
        else:
            issue_accent = accent
        fg = "rgba(220, 220, 220, 230)" if enabled else "rgba(160, 160, 160, 200)"
        hint = "rgba(210, 210, 220, 110)" if enabled else "rgba(160, 160, 170, 90)"
        self.setStyleSheet(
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
            QLabel#StepIO {{
                color: rgba(180, 190, 205, 150);
                font-size: 11px;
            }}
            QLabel#StepIssue {{
                color: rgba(255, 150, 150, 220);
                font-size: 11px;
            }}
            QLabel#StepWarning {{
                color: rgba(255, 204, 128, 220);
                font-size: 11px;
            }}
            QLabel#FlowHint {{
                color: {hint};
            }}
            """
        )
