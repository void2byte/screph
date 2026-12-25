"""Small consumer for the shared Screph voice-session runtime."""

from __future__ import annotations

import uuid

from PySide6.QtCore import QObject, Signal

from voice_control.ui.session_event_bridge import VoiceSessionEventBridge


class VoiceTranscriptController(QObject):
    """Insert only a completed transcript; the runtime remains host-owned."""

    transcript_ready = Signal(str)
    status_changed = Signal(str)

    def __init__(self, runtime, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._handle = None
        self._bridge = VoiceSessionEventBridge(self, self._on_event)

    @property
    def available(self) -> bool:
        return callable(getattr(self._runtime, "start_session", None))

    @property
    def active(self) -> bool:
        return self._handle is not None

    def toggle(self) -> bool:
        return self.finish() if self.active else self.start()

    def start(self) -> bool:
        if not self.available:
            self.status_changed.emit(self.tr("Голосовой ввод недоступен: runtime не подключён."))
            return False
        self.cancel()
        try:
            self._handle = self._runtime.start_session(
                consumer_request_id=f"cv-programmable:{uuid.uuid4().hex}",
            )
            self._bridge.bind(self._handle)
            self.status_changed.emit(self.tr("Идёт запись. Завершите запись в голосовом вводе."))
            return True
        except Exception as exc:
            self._handle = None
            self.status_changed.emit(self.tr("Не удалось начать голосовой ввод: {error}").format(error=exc))
            return False

    def cancel(self) -> None:
        self._bridge.unbind()
        handle, self._handle = self._handle, None
        cancel = getattr(handle, "cancel", None)
        if callable(cancel):
            cancel()

    def finish(self) -> bool:
        handle = self._handle
        finisher = getattr(handle, "finish_input", None)
        if not callable(finisher):
            self.status_changed.emit(self.tr("Этот голосовой runtime не поддерживает завершение записи."))
            return False
        try:
            if bool(finisher()):
                self.status_changed.emit(self.tr("Запись завершена, ожидается распознавание."))
                return True
        except Exception as exc:
            self.status_changed.emit(self.tr("Не удалось завершить запись: {error}").format(error=exc))
            return False
        return False

    def shutdown(self) -> None:
        self.cancel()

    def _on_event(self, event) -> None:
        handle = self._handle
        if handle is None:
            return
        actual = str(getattr(getattr(event, "metadata", None), "session_id", "") or "")
        if actual != str(getattr(handle, "session_id", "") or ""):
            return
        # Terminal events expose the complete user transcript. Avoid partial
        # insertion while a user is still speaking.
        if hasattr(event, "final_text"):
            text = str(getattr(event, "final_text", "") or "").strip()
            self._bridge.unbind()
            self._handle = None
            if text:
                self.transcript_ready.emit(text)
            else:
                failure = getattr(event, "failure", None)
                message = str(getattr(failure, "message", "") or "").strip()
                self.status_changed.emit(
                    message or self.tr("Голосовой ввод завершён без текста.")
                )
