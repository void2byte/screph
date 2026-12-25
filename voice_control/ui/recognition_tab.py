"""
Recognition tab for the speech recognition graphical interface.
"""

from ui_common import notifications

import os
import logging
import weakref
from functools import partial
from html import escape
from typing import Any
from datetime import datetime

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QTextEdit,
    QGroupBox,
    QFileDialog,
    QApplication,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor

from voice_control.runtime_paths import get_voice_runtime_file
from voice_control.runtime_settings import VoiceRecognizerRuntimeState
from voice_control.session import SessionTerminal, VoiceTerminalStatus

logger = logging.getLogger(__name__)
_MAX_RESULT_HISTORY_CHARS = 1024 * 1024
_MAX_ERROR_UI_CHARS = 8192


def _html_text(value: object) -> str:
    return escape(str(value), quote=False)


def _html_label(label: object) -> str:
    return f"<b>{_html_text(label)}:</b>"


def _html_label_value(label: object, value: object) -> str:
    return f"<b>{_html_text(label)}:</b> {_html_text(value)}"


def _html_pre(value: object) -> str:
    return f"<pre>{_html_text(value)}</pre>"


def _html_error(label: object, error: object) -> str:
    return (
        "<span style='color:red'>"
        f"<b>{_html_text(label)}:</b> {_html_text(error)}"
        "</span>"
    )


def _cancel_destroyed_tab_session(tab_ref, *_args) -> None:
    """Cancel a tab-owned handle without dereferencing a live Qt object."""

    tab = tab_ref()
    if tab is None:
        return
    handle = getattr(tab, "_active_voice_session_handle", None)
    if handle is None:
        return
    try:
        handle.cancel()
    except Exception:
        logger.exception(
            "Failed to cancel recognition-tab voice session on destruction"
        )


class RecognitionTab(QWidget):
    """Speech recognition tab."""

    def __init__(
        self,
        settings_manager,
        parent=None,
        *,
        session_runtime=None,
    ):
        """
        Initialization of the recognition tab.

        Args:
            parent: Parent widget
        """
        super().__init__(parent)
        if session_runtime is None:
            raise ValueError(
                "RecognitionTab requires the host voice session runtime; "
                "the legacy recognizer lifecycle is not a production entry."
            )
        self.settings_manager = settings_manager
        self.session_runtime = session_runtime
        self.recognizer = None
        self.voice_widget = None
        self.voice_widget_error_label = None
        self.retry_voice_widget_button = None
        self._voice_widget_initialization_error = ""
        self._active_voice_session_handle = None
        self._active_voice_session_id: str | None = None
        self.destroyed.connect(
            partial(_cancel_destroyed_tab_session, weakref.ref(self))
        )

        # Component initialization
        self.init_ui()

        # Directory for saving results
        self.results_dir = os.fspath(
            get_voice_runtime_file("recognition_results")
        )
        os.makedirs(self.results_dir, exist_ok=True)

    def retranslate_ui(self):
        self.voice_input_group.setTitle(self.tr("Голосовой ввод"))
        self._refresh_selected_provider_label()
        self.results_group.setTitle(self.tr("Журнал распознавания"))
        self.results_text.setPlaceholderText(
            self.tr("Здесь будет отображаться распознанный текст...")
        )
        self.clear_results_button.setText(self.tr("Очистить"))
        self.save_results_button.setText(self.tr("Экспортировать журнал"))

        if hasattr(self.voice_widget, "retranslate_ui"):
            self.voice_widget.retranslate_ui()
        if self.voice_widget_error_label is not None:
            self.voice_widget_error_label.setText(
                self._voice_widget_error_text()
            )
        if self.retry_voice_widget_button is not None:
            self.retry_voice_widget_button.setText(
                self.tr("Повторить инициализацию")
            )

    def init_ui(self):
        """Initialization of the user interface."""
        # Tab layout
        layout = QVBoxLayout(self)

        # Creation of the voice input group
        self.voice_input_group = QGroupBox()
        self._voice_input_layout = QVBoxLayout(self.voice_input_group)
        self.selected_provider_label = QLabel(self.voice_input_group)
        self.selected_provider_label.setObjectName("selectedVoiceProviderLabel")
        self.selected_provider_label.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_provider_label.setWordWrap(True)
        self._voice_input_layout.addWidget(self.selected_provider_label)
        self._initialize_voice_widget()

        # Add the voice input group to the layout
        layout.addWidget(self.voice_input_group)

        # Results group
        self.results_group = QGroupBox()
        results_layout = QVBoxLayout(self.results_group)

        # Field for showing results
        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setAcceptRichText(False)
        results_layout.addWidget(self.results_text)

        # Result control buttons
        buttons_layout = QHBoxLayout()

        self.clear_results_button = QPushButton()
        self.clear_results_button.clicked.connect(self.clear_results)
        buttons_layout.addWidget(self.clear_results_button)

        self.save_results_button = QPushButton()
        self.save_results_button.clicked.connect(self.save_results)
        buttons_layout.addWidget(self.save_results_button)

        results_layout.addLayout(buttons_layout)

        layout.addWidget(self.results_group)

        self.retranslate_ui()

    def _initialize_voice_widget(self) -> None:
        """Create the requested annotation UI or expose an explicit error state."""

        self._clear_voice_widget_error_state()
        try:
            from voice_control.voice_annotation_widget import VoiceAnnotationWidget

            # Embedded runtime must use the same backend as its settings tab.
            self.voice_widget = VoiceAnnotationWidget(
                self.voice_input_group,
                settings_manager=self.settings_manager,
                session_runtime=self.session_runtime,
            )
            self.voice_widget.voice_session_started.connect(
                self._on_voice_session_started
            )
            self.voice_widget.voice_session_terminal.connect(
                self._on_voice_session_terminal
            )
            self._voice_input_layout.addWidget(self.voice_widget)
            self._voice_widget_initialization_error = ""
            logger.info("Voice annotation widget added successfully")
        except Exception as error:
            self.voice_widget = None
            self._voice_widget_initialization_error = str(error)
            logger.exception(
                "voice.annotation_widget_initialization_failed: %s",
                error,
            )

            self.voice_widget_error_label = QLabel(
                self._voice_widget_error_text(),
                self.voice_input_group,
            )
            self.voice_widget_error_label.setObjectName(
                "voiceWidgetInitializationError"
            )
            self.voice_widget_error_label.setWordWrap(True)
            self.voice_widget_error_label.setTextFormat(
                Qt.TextFormat.PlainText
            )
            self.voice_widget_error_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self.voice_widget_error_label.setStyleSheet("color: #c62828;")
            self._voice_input_layout.addWidget(self.voice_widget_error_label)

            self.retry_voice_widget_button = QPushButton(
                self.tr("Повторить инициализацию"),
                self.voice_input_group,
            )
            self.retry_voice_widget_button.clicked.connect(
                self._initialize_voice_widget
            )
            self._voice_input_layout.addWidget(self.retry_voice_widget_button)

    def _on_voice_session_started(self, handle) -> None:
        self._active_voice_session_handle = handle
        self._active_voice_session_id = str(handle.session_id)

    def _on_voice_session_terminal(self, event) -> None:
        if not isinstance(event, SessionTerminal):
            return
        actual_session_id = str(event.metadata.session_id)
        if (
            self._active_voice_session_id is None
            or actual_session_id != self._active_voice_session_id
        ):
            logger.warning(
                (
                    "Ignoring stale recognition-tab terminal: "
                    "expected=%s actual=%s"
                ),
                self._active_voice_session_id,
                actual_session_id,
            )
            return
        self._active_voice_session_handle = None
        self._active_voice_session_id = None
        if event.status in {
            VoiceTerminalStatus.COMPLETED,
            VoiceTerminalStatus.COMPLETED_EMPTY,
        }:
            self.on_speech_recognized(event.final_text)
        elif event.status is VoiceTerminalStatus.FAILED:
            message = (
                event.failure.message
                if event.failure is not None
                else self.tr("Неизвестная ошибка сеанса распознавания")
            )
            error_label = self.tr("Ошибка распознавания")
            self._append_plain_result(f"{error_label}: {message}")

    def cancel_voice_session(self) -> bool:
        """Cancel the session started by this tab through its public handle."""

        handle = self._active_voice_session_handle
        if handle is None:
            return False
        try:
            return bool(handle.cancel())
        except Exception:
            logger.exception("Failed to cancel recognition-tab voice session")
            return False

    def _voice_widget_error_text(self) -> str:
        return self.tr(
            "Голосовой ввод недоступен. Другой виджет или распознаватель "
            "не был выбран автоматически.\n\nОшибка: {error}"
        ).format(
            error=(
                self._voice_widget_initialization_error[:_MAX_ERROR_UI_CHARS]
                or "unknown"
            )
        )

    def _clear_voice_widget_error_state(self) -> None:
        for attribute in (
            "voice_widget_error_label",
            "retry_voice_widget_button",
        ):
            widget = getattr(self, attribute, None)
            if widget is not None:
                self._voice_input_layout.removeWidget(widget)
                widget.deleteLater()
                setattr(self, attribute, None)

    def set_recognizer(self, recognizer: Any):
        """
        Setting the speech recognizer.

        Args:
            recognizer: Speech recognizer
        """
        if self.session_runtime is not None:
            if recognizer is not None:
                raise RuntimeError(
                    "RecognitionTab cannot inject a recognizer while the host "
                    "voice session runtime owns provider construction."
                )
            self.recognizer = None
            apply_settings = getattr(
                self.voice_widget,
                "apply_recognition_settings",
                None,
            )
            if callable(apply_settings):
                apply_settings(None)
            self._refresh_selected_provider_label()
            return
        self.recognizer = recognizer

        # If the voice annotation widget is used, pass the recognizer to it
        if (
            hasattr(self, "voice_widget")
            and self.voice_widget
        ):
            try:
                # Try to set the recognizer in the voice annotation widget
                if hasattr(self.voice_widget, "recognizer"):
                    self.voice_widget.recognizer = recognizer
                    logger.info(
                        "Recognizer set in the voice annotation widget"
                    )
            except Exception as e:
                logger.error(
                    f"Error while setting the recognizer in the voice annotation widget: {e}"
                )

    def _refresh_selected_provider_label(self) -> None:
        try:
            selection = VoiceRecognizerRuntimeState.load(self.settings_manager)
            provider = {
                "vosk": "Vosk",
                "yandex": "Yandex SpeechKit",
                "google": "Google Cloud Speech-to-Text",
                "openai": "OpenAI Speech",
                "chatgpt": "ChatGPT / Codex",
            }.get(selection.recognizer_type, selection.recognizer_type)
            mode = (
                self.tr("потоковый")
                if selection.is_streaming_selected()
                else self.tr("обычный")
            )
            text = self.tr(
                "Поставщик распознавания речи: {provider}. Режим: {mode}."
            ).format(provider=provider, mode=mode)
        except Exception as exc:
            logger.warning(
                "Failed to refresh selected recognition provider",
                exc_info=exc,
            )
            text = self.tr("Не удалось прочитать выбранного поставщика распознавания речи.")
        label = getattr(self, "selected_provider_label", None)
        if label is not None:
            label.setText(text)

    def on_speech_recognized(self, text: str):
        """
        Handler of the speech recognition event from the voice annotation widget.

        Args:
            text: Recognized text
        """
        if not text.strip():
            return

        # Add text to the results field
        timestamp = datetime.now().strftime("%H:%M:%S")
        recognized_at_label = self.tr("Распознано в")
        self._append_plain_result(
            "\n".join(
                (
                    f"{recognized_at_label} {timestamp}:",
                    str(text),
                    "─" * 40,
                )
            )
        )

        # Scroll the results field down
        self.results_text.verticalScrollBar().setValue(
            self.results_text.verticalScrollBar().maximum()
        )

    def _append_plain_result(self, value: object) -> None:
        cursor = self.results_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.results_text.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText(str(value))
        plain_text = self.results_text.toPlainText()
        if len(plain_text) <= _MAX_RESULT_HISTORY_CHARS:
            return
        notice = self.tr("[Более ранние записи удалены из журнала распознавания.]")
        tail_size = max(
            0,
            _MAX_RESULT_HISTORY_CHARS - len(notice) - 1,
        )
        self.results_text.setPlainText(
            f"{notice}\n{plain_text[-tail_size:]}"
        )

    def on_recording_stopped(self, file_path: str):
        """
        Recording-finished handler for an explicitly connected recording widget.

        Args:
            file_path: Path to the recorded file
        """
        if self.recognizer is None:
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Сначала настройте API-ключ и параметры распознавания"),
            )
            return

        # Recognize the recorded file
        self.recognize_audio_file(file_path)

    def recognize_audio_file(self, file_path: str):
        """
        Audio file recognition.

        Args:
            file_path: Path to the audio file
        """
        try:
            file_recognition_label = self.tr("Распознавание файла")
            start_label = self.tr("Начало")
            parameters_label = self.tr("Используемые параметры")
            language_label = self.tr("Язык")
            model_label = self.tr("Модель")
            processing_type_label = self.tr("Тип обработки")
            audio_format_label = self.tr("Формат аудио")
            sample_rate_label = self.tr("Частота дискретизации")
            hertz_label = self.tr("Гц")
            file_label = self.tr("Файл")
            bytes_label = self.tr("байт")
            text_label = self.tr("Общий текст")
            normalized_text_label = self.tr("Общий нормализованный текст")
            channel_label = self.tr("Канал")
            raw_text_label = self.tr("Исходный текст")
            normalized_channel_text_label = self.tr("Нормализованный текст")
            utterances_label = self.tr("Фрагменты речи")
            recognition_params_label = self.tr("Параметры распознавания")
            completed_label = self.tr("Завершено")

            # Show a message that recognition has started
            self.results_text.append(
                f"<b>{_html_text(file_recognition_label)}: "
                f"{_html_text(os.path.basename(file_path))}</b>"
            )
            self.results_text.append(
                f"<i>{_html_text(start_label)}: "
                f"{_html_text(datetime.now().strftime('%H:%M:%S'))}</i>"
            )
            QApplication.processEvents()

            # Recognize the file
            self.results_text.append(_html_label(parameters_label))
            self.results_text.append(
                _html_label_value(language_label, self.recognizer.language)
            )
            self.results_text.append(
                _html_label_value(model_label, self.recognizer.model)
            )
            self.results_text.append(
                _html_label_value(
                    processing_type_label,
                    self.recognizer.processing_type,
                )
            )
            self.results_text.append(
                _html_label_value(audio_format_label, self.recognizer.audio_format)
            )
            self.results_text.append(
                _html_label_value(
                    sample_rate_label,
                    f"{self.recognizer.sample_rate} {hertz_label}",
                )
            )
            self.results_text.append("<hr>")

            # Add file information
            file_size = os.path.getsize(file_path)
            self.results_text.append(
                _html_label_value(
                    file_label,
                    f"{os.path.basename(file_path)} ({file_size} {bytes_label})",
                )
            )

            # Recognize the file
            logger.info(f"Starting file recognition: {file_path}")

            # Update the interface during a long operation
            QApplication.processEvents()

            # Recognize the file
            result = self.recognizer.recognize_file(file_path)

            # Output the results
            if result["success"]:
                # Check whether there is overall text
                if "text" in result and result["text"].strip():
                    self.results_text.append(_html_label(text_label))
                    self.results_text.append(_html_pre(result["text"]))

                if "normalized_text" in result and result["normalized_text"].strip():
                    self.results_text.append(
                        _html_label(normalized_text_label)
                    )
                    self.results_text.append(_html_pre(result["normalized_text"]))

                # Output the results by channel
                if "results" in result and result["results"]:
                    for channel_result in result["results"]:
                        self.results_text.append(
                            f"<hr><b>{_html_text(channel_label)}: "
                            f"{_html_text(channel_result['channel'])}</b>"
                        )

                        raw_text = channel_result.get("raw_text", "")
                        if raw_text and raw_text.strip():
                            self.results_text.append(
                                _html_label(raw_text_label)
                            )
                            self.results_text.append(_html_pre(raw_text))

                        normalized_text = channel_result.get("normalized_text", "")
                        if normalized_text and normalized_text.strip():
                            self.results_text.append(
                                _html_label(normalized_channel_text_label)
                            )
                            self.results_text.append(_html_pre(normalized_text))

                        utterances = channel_result.get("utterances", [])
                        if utterances:
                            self.results_text.append(
                                _html_label(utterances_label)
                            )
                            for utterance in utterances:
                                self.results_text.append(
                                    _html_text(
                                        f"- {utterance.get('text', '')} "
                                        f"[{utterance.get('start', 0):.3f} - "
                                        f"{utterance.get('end', 0):.3f}]"
                                    )
                                )

                    self.results_text.append(
                        _html_label(recognition_params_label)
                    )
                    self.results_text.append(
                        _html_label_value(language_label, self.recognizer.language)
                    )
                    self.results_text.append(
                        _html_label_value(model_label, self.recognizer.model)
                    )
                    self.results_text.append(
                        _html_label_value(
                            processing_type_label,
                            self.recognizer.processing_type,
                        )
                    )
                    self.results_text.append(
                        _html_label_value(
                            audio_format_label,
                            self.recognizer.audio_format,
                        )
                    )
                    self.results_text.append(
                        _html_label_value(
                            sample_rate_label,
                            f"{self.recognizer.sample_rate} {hertz_label}",
                        )
                    )

            else:
                self.results_text.append(
                    _html_error(self.tr("Ошибка"), result["error"])
                )

            self.results_text.append(
                f"<i>{_html_text(completed_label)}: "
                f"{_html_text(datetime.now().strftime('%H:%M:%S'))}</i><br>"
            )

            # Scroll to the end
            self.results_text.verticalScrollBar().setValue(
                self.results_text.verticalScrollBar().maximum()
            )

        except Exception as e:
            logger.error(f"Error while recognizing the file: {e}")
            self.results_text.append(
                _html_error(self.tr("Ошибка"), e)
            )

    def clear_results(self):
        """Clearing of recognition results."""
        self.results_text.clear()

    def save_results(self):
        """Saving recognition results to a file."""
        if self.results_text.toPlainText().strip() == "":
            notifications.warning(
                self, self.tr("Ошибка"), self.tr("Журнал распознавания пуст")
            )
            return

        # Generate the file name
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_path = os.path.join(
            self.results_dir, f"recognition_results_{timestamp}.txt"
        )

        # Open the save dialog
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспортировать журнал распознавания"),
            default_path,
            self.tr("Текстовые файлы (*.txt)"),
        )

        if file_path:
            try:
                # Save the results
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(self.results_text.toPlainText())

                notifications.information(
                    self,
                    self.tr("Успех"),
                    self.tr("Журнал распознавания экспортирован в:\n{}").format(file_path),
                )

            except Exception as e:
                logger.error(f"Error while exporting the recognition log: {e}")
                notifications.critical(
                    self,
                    self.tr("Ошибка"),
                    self.tr("Ошибка при экспорте журнала распознавания: {}").format(e),
                )
