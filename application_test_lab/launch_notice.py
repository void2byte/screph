"""Informative, nonblocking introduction to a demonstration's launch location."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QGroupBox, QLabel, QScrollArea, QVBoxLayout, QWidget

from ui_common.audio_description import AudioDescription

from .launch_notice_content import speech_for_modes
from .narration import narration_asset


@dataclass(frozen=True)
class LaunchNoticeEntry:
    title: str
    mode: Literal["current", "isolated"]
    reason: str = ""


class LaunchNotice(QDialog):
    """Explain a batch; silent launches wait for an explicit Continue."""

    proceed_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, entries: Sequence[LaunchNoticeEntry], parent=None, *, narration_enabled=True,
                 narration_locale="ru-RU"):
        super().__init__(parent)
        self.narration_enabled = bool(narration_enabled)
        from .narration_locales import narration_locale as validate_locale
        self.narration_locale = validate_locale(narration_locale)
        self.entries = tuple(entries)
        if not self.entries or any(entry.mode not in {"current", "isolated"} for entry in self.entries):
            raise ValueError("Launch notice needs entries with supported modes")
        self._speech = speech_for_modes({entry.mode for entry in self.entries})
        self._audio: AudioDescription | None = None
        self._resolved = False
        self._started = False
        self.setObjectName("demoLaunchNotice")
        self.setModal(True)
        self.resize(620, 420)

        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setObjectName("demoLaunchSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setObjectName("demoLaunchEntriesScroll")
        body = QWidget(scroll)
        body_layout = QVBoxLayout(body)
        self._groups: dict[str, QGroupBox] = {}
        for mode in ("current", "isolated"):
            selected = [entry for entry in self.entries if entry.mode == mode]
            if not selected:
                continue
            group = QGroupBox(body)
            group.setObjectName(f"demoLaunchGroup_{mode}")
            group_layout = QVBoxLayout(group)
            for entry in selected:
                line = QLabel(entry.title + (" — " + entry.reason if entry.reason else ""), group)
                line.setTextFormat(Qt.TextFormat.PlainText)
                line.setWordWrap(True)
                group_layout.addWidget(line)
            self._groups[mode] = group
            body_layout.addWidget(group)
        body_layout.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        self.status = QLabel(self)
        self.status.setObjectName("demoLaunchNarrationStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(self)
        self.continue_button = buttons.addButton(QDialogButtonBox.StandardButton.Ok)
        self.continue_button.setObjectName("demoLaunchContinue")
        self.cancel_button = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setObjectName("demoLaunchCancel")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Где пройдёт демонстрация"))
        self.summary.setText(
            self.tr("Показ начнётся после короткого объяснения. Чтобы начать сразу, нажмите «Продолжить».")
            if self.narration_enabled else
            self.tr("Демонстрация пройдёт без озвучки. Проверьте, где начнётся показ, и нажмите «Продолжить»."))
        if "current" in self._groups:
            self._groups["current"].setTitle(self.tr("В текущем окне"))
        if "isolated" in self._groups:
            self._groups["isolated"].setTitle(self.tr("В отдельном учебном окне"))
        self.continue_button.setText(self.tr("Продолжить"))
        self.cancel_button.setText(self.tr("Отменить"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "continue_button"):
            self.retranslate_ui()

    def open(self) -> None:
        super().open()
        if not self._started:
            self._started = True
            if self.narration_enabled:
                QTimer.singleShot(0, self._start_narration)

    def _start_narration(self) -> None:
        if not self.narration_enabled or self._resolved or not self.isVisible():
            return
        try:
            from .narration_locales import localized_text
            path = narration_asset(localized_text(self._speech, self.narration_locale),
                                   locale=self.narration_locale)
            self._audio = AudioDescription(self)
            self._audio.finished.connect(self._narration_finished)
            self._audio.failed.connect(self._narration_failed)
            self._audio.play(path)
        except Exception as error:
            self._show_audio_error(str(error))

    def _narration_failed(self, message: str) -> None:
        if not self._resolved:
            self._show_audio_error(message)

    def _narration_finished(self) -> None:
        if not self._resolved and self._audio is not None and not self._audio.error:
            self.accept()

    def _show_audio_error(self, message: str) -> None:
        self.status.setText(self.tr("Озвучка недоступна: {message}. Нажмите «Продолжить», чтобы начать без звука.").format(
            message=message))
        self.status.show()

    def _stop_audio(self) -> None:
        if self._audio is not None:
            self._audio.stop()

    def accept(self) -> None:
        if self._resolved:
            return
        self._resolved = True
        self._stop_audio()
        super().accept()
        self.proceed_requested.emit()

    def reject(self) -> None:
        if self._resolved:
            return
        self._resolved = True
        self._stop_audio()
        super().reject()
        self.cancel_requested.emit()
