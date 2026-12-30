from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QT_TRANSLATE_NOOP, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QTextEdit, QWidget

from voice_control.session import SessionTerminal, VoiceTerminalStatus


logger = logging.getLogger(__name__)


class ChatVoiceController:
    """Owns the Codegen voice window and one active dictation session."""

    def __init__(
        self,
        *,
        parent: QWidget,
        settings_manager: object,
        session_runtime: object | None,
        chat_input: QTextEdit,
        translate: Callable[[str], str],
        set_status: Callable[..., None],
        widget_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._parent = parent
        self._settings_manager = settings_manager
        self._session_runtime = session_runtime
        self._chat_input = chat_input
        self._translate = translate
        self._set_status = set_status
        self._widget_factory = widget_factory
        self._widget = None
        self._session_handle = None
        self._session_id: str | None = None

    def start(self) -> None:
        widget = self._widget
        try:
            if widget is not None:
                self._reuse_widget(widget)
                return
        except Exception:
            self.cancel()
            self._dispose_widget(widget)

        self._set_status(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Инициализация голосового ввода...")),
            color="gray",
        )
        QApplication.processEvents()
        if self._session_runtime is None:
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Голосовой runtime не был подключён")),
                color="red",
            )
            return

        try:
            widget = self._create_widget()
        except Exception as exc:
            logger.warning("Failed to create voice dictation widget: %s", exc)
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Голосовой ввод недоступен")),
                color="red",
            )
            return
        self._widget = widget
        self._session_handle = None
        self._session_id = None
        widget.voice_session_started.connect(self._remember_session)
        widget.voice_session_terminal.connect(self._accept_terminal)
        widget.destroyed.connect(self._clear_widget)
        try:
            widget.open_as_window(stay_on_top=True)
            widget.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            self._schedule_recording_start(widget)
            self._set_status(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Готов к диктовке")), color="green")
        except Exception as exc:
            logger.warning("Failed to open voice dictation widget: %s", exc)
            self.cancel()
            self._dispose_widget(widget)
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Не удалось открыть окно диктовки")),
                color="red",
            )

    def cancel(self) -> None:
        handle = self._session_handle
        if (
            handle is not None
            and self._session_id is not None
            and str(getattr(handle, "session_id", "")) == self._session_id
        ):
            try:
                if not handle.state.is_terminal:
                    handle.cancel()
            except Exception:
                logger.exception("Failed to cancel Codegen voice session")
        self._session_handle = None
        self._session_id = None
        widget = self._widget
        if widget is not None:
            reset = getattr(widget, "reset_voice_session_ui", None)
            if callable(reset):
                reset(hide_widget=True)

    def close(self) -> None:
        self.cancel()
        self._dispose_widget(self._widget)

    def _reuse_widget(self, widget: object) -> None:
        if widget.isVisible():
            handle = self._session_handle
            if self._session_id is not None:
                if (
                    handle is not None
                    and str(getattr(handle, "session_id", "")) == self._session_id
                    and not handle.state.is_terminal
                ):
                    handle.finish_input()
                return
        else:
            widget.show()
        widget.raise_()
        widget.activateWindow()
        self._schedule_recording_start(widget)

    def _schedule_recording_start(self, widget: object) -> None:
        if self._session_id is not None:
            return
        handle = widget.start_voice_session(
            consumer_request_id=f"codegen:{uuid.uuid4().hex}",
        )
        if handle is None:
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Не удалось запустить голосовую сессию")),
                color="red",
            )
            return
        self._remember_session(handle)

    def _create_widget(self) -> object:
        factory = self._widget_factory
        if factory is None:
            from voice_control.voice_annotation_widget import VoiceAnnotationWidget

            factory = VoiceAnnotationWidget
        return factory(
            parent=self._parent,
            settings_manager=self._settings_manager,
            session_runtime=self._session_runtime,
        )

    def _remember_session(self, handle: object) -> None:
        self._session_handle = handle
        self._session_id = str(handle.session_id)

    def _accept_terminal(self, event: object) -> None:
        if not isinstance(event, SessionTerminal):
            return
        if (
            self._session_id is None
            or str(event.metadata.session_id) != self._session_id
        ):
            logger.warning(
                "Ignoring stale codegen voice terminal: expected=%s actual=%s",
                self._session_id,
                event.metadata.session_id,
            )
            return
        self._session_handle = None
        self._session_id = None
        if event.status in {
            VoiceTerminalStatus.COMPLETED,
            VoiceTerminalStatus.COMPLETED_EMPTY,
        }:
            self._accept_prompt(event.final_text)
        elif event.status is VoiceTerminalStatus.FAILED:
            detail = (
                event.failure.message
                if event.failure is not None
                else self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Неизвестная ошибка голосовой сессии"))
            )
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "Ошибка диктовки: {detail}",
                )).format(detail=detail),
                color="red",
            )
        widget = self._widget
        if widget is not None:
            reset = getattr(widget, "reset_voice_session_ui", None)
            if callable(reset):
                reset(hide_widget=True)

    def _accept_prompt(self, text: str) -> None:
        normalized = " ".join(str(text or "").split()).strip()
        if not normalized:
            return
        current = self._chat_input.toPlainText()
        self._chat_input.setPlainText(
            current + " " + normalized if current else normalized
        )
        cursor = self._chat_input.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._chat_input.setTextCursor(cursor)
        if self._widget is not None:
            self._widget.hide()

    def _clear_widget(self, *_args: object) -> None:
        self._widget = None
        self._session_handle = None
        self._session_id = None

    def _dispose_widget(self, widget: object | None) -> None:
        if widget is None:
            return
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            logger.exception("Failed to dispose Codegen voice widget")
        finally:
            if widget is self._widget:
                self._clear_widget()
