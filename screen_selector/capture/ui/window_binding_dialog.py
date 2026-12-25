"""Explicit startup selection; the caller owns the injected capture session."""
from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import os
import time

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.window_contracts import WindowFrame, WindowInfo
from screph_capture.window_target import WindowHint


class WindowBindingDialog(QDialog):
    """No hint matching, automatic first-row choice, or native I/O in Qt."""

    def __init__(self, session: WindowCaptureSession, *, hint: WindowHint, parent=None):
        super().__init__(parent)
        self.session = session
        self.hint = hint
        self.selected_window: WindowInfo | None = None
        self._candidate_window: WindowInfo | None = None
        self._ticket = None
        self._stage = ""
        self._finished = False
        self._capture_deadline = 0.0
        self._selection_revision = None
        self._error_code = ""
        self.setObjectName("projectWindowBindingDialog")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        row = QHBoxLayout()
        self.windows = QComboBox(self)
        self.windows.setObjectName("projectWindowCandidates")
        self.windows.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.windows.setMinimumContentsLength(28)
        row.addWidget(self.windows, 1)
        self.refresh = QPushButton(self)
        set_compact_icon(self.refresh, self.tr("Обновить список окон"), glyph="refresh")
        self.refresh.setObjectName("refreshProjectWindowCandidates")
        row.addWidget(self.refresh)
        layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setObjectName("confirmProjectWindow")
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self._confirm_selection)
        self.buttons.rejected.connect(self.reject)
        self.refresh.clicked.connect(self._refresh)
        self.windows.currentIndexChanged.connect(self._update_enabled)
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._poll)
        self.retranslate_ui()
        self._update_enabled()
        QTimer.singleShot(0, self, self._refresh)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Окно для выполнения программы"))
        self.description.setText(self.tr(
            "Выберите текущее окно. В проекте сохранено описание: {title} ({class_name})."
        ).format(title=self.hint.title or self.tr("без названия"), class_name=self.hint.class_name))
        self.windows.setPlaceholderText(self.tr("Выберите окно"))
        self.windows.setAccessibleName(self.tr("Окно для выполнения программы"))
        set_compact_icon(self.refresh, self.tr("Обновить список окон"), glyph="refresh")
        self.confirm.setText(self.tr("Выбрать"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Отмена"))
        self._render_status()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _render_status(self):
        if self._error_code:
            self.status.setText(self.tr("Окно недоступно ({code}). Обновите список и повторите выбор.").format(code=self._error_code))
        elif self._stage in {"select", "capture", "suspend"}:
            self.status.setText(self.tr("Проверка выбранного окна…"))
        elif self._stage:
            self.status.setText(self.tr("Получение списка окон…"))
        else:
            self.status.setText(self.tr("Подтвердите выбор окна, чтобы продолжить."))

    def _update_enabled(self, *_args):
        busy = self._ticket is not None
        self.windows.setEnabled(not busy and not self._finished)
        self.refresh.setEnabled(not busy and not self._finished)
        self.confirm.setEnabled(not busy and not self._finished and isinstance(self.windows.currentData(), WindowInfo))

    def _submit(self, stage, ticket):
        self._stage = stage
        self._ticket = ticket
        self._error_code = ""
        self._render_status()
        self._update_enabled()
        self._timer.start()

    def _refresh(self):
        if self._finished or self._ticket is not None:
            return
        self.windows.clear()
        self.windows.setCurrentIndex(-1)
        state = self.session.snapshot()
        if state["state"] == "new":
            self._submit("open", self.session.open())
        elif state["state"] == "active":
            self._submit("enumerate", self.session.enumerate_windows(exclude_process_id=os.getpid()))
        elif state["state"] == "failed":
            # Refresh is an explicit new-epoch request; Session admits it only
            # after proof of cleanup, and old references are never replayed.
            self._submit("open", self.session.reopen())
        else:
            self._fail("window_not_ready")

    def _confirm_selection(self):
        window = self.windows.currentData()
        if self._finished or self._ticket is not None or not isinstance(window, WindowInfo):
            return
        ticket = self.session.select(window.reference)
        self._selection_revision = ticket.selection_revision
        self._submit("select", ticket)

    def _capture(self):
        remaining = self._capture_deadline - time.monotonic()
        if remaining <= 0:
            self._fail("window_frame_deadline_exceeded")
            return
        self._submit("capture", self.session.capture(cursor_capture=False, timeout=min(2.5, remaining)))

    def _poll(self):
        ticket = self._ticket
        if self._finished or ticket is None:
            self._timer.stop()
            return
        result = ticket.poll()
        if result is None:
            return
        self._ticket = None
        self._timer.stop()
        if not result.ok:
            if self._stage == "capture" and result.error_kind == "pending":
                self._capture()
            else:
                self._fail(result.error_code)
            return
        if self._stage == "open":
            self._submit("enumerate", self.session.enumerate_windows(exclude_process_id=os.getpid()))
        elif self._stage == "enumerate":
            self.windows.blockSignals(True)
            self.windows.clear()
            for window in result.value:
                title = window.title or self.tr("Без названия")
                self.windows.addItem(f"{title} — {window.class_name}", window)
            self.windows.setCurrentIndex(-1)
            self.windows.blockSignals(False)
            self._stage = ""
            self._render_status()
            self._update_enabled()
        elif self._stage == "select":
            self._capture_deadline = time.monotonic() + 5.0
            self._capture()
        elif self._stage == "capture":
            state = self.session.snapshot()
            frame = result.value
            if (not isinstance(frame, WindowFrame)
                    or state["selection_revision"] != self._selection_revision
                    or state["selected_reference"] != frame.window.reference
                    or state["state"] != "active"):
                self._fail("window_selection_stale")
                return
            # The program needs a retained window claim for coordinates, not
            # an idle graphics pipeline or its system capture border.
            self._candidate_window = frame.window
            self._submit("suspend", self.session.suspend_capture())
        elif self._stage == "suspend":
            state = self.session.snapshot()
            window = self._candidate_window
            if (window is None
                    or state["selection_revision"] != self._selection_revision
                    or state["selected_reference"] != window.reference
                    or state["state"] != "active"):
                self._fail("window_selection_stale")
                return
            self.selected_window = window
            self._candidate_window = None
            self._finished = True
            self._update_enabled()
            super().accept()
        elif self._stage == "suspend_failure":
            self._stage = ""
            self._render_status()
            self._update_enabled()

    def _fail(self, code):
        suspend = self._stage == "capture" and self.session.snapshot()["state"] == "active"
        self._ticket = None
        self._stage = ""
        self._error_code = code
        self._timer.stop()
        self.session.select(None)
        self._candidate_window = None
        self.selected_window = None
        if suspend:
            self._submit("suspend_failure", self.session.suspend_capture())
            self._error_code = code
        self._render_status()
        self._update_enabled()

    def reject(self):
        self._finished = True
        self._ticket = None
        self._timer.stop()
        self.session.select(None)
        self._candidate_window = None
        self.selected_window = None
        super().reject()
