import logging
from ui_common.assets import load_icon
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QTextEdit,
    QApplication,
    QSizePolicy,
    QLabel,
)
from PySide6.QtCore import Signal, Qt, QPropertyAnimation, QSize, QTimer, QEvent
from voice_control.session.contracts import DEFAULT_MAX_TRANSCRIPT_CHARS
from voice_control.ui.waveform_widget import WaveformSpectrumWidget


logger = logging.getLogger(__name__)


class VoiceAnnotationView(QWidget):
    text_set = Signal(str)
    record_button_pressed = Signal()
    pause_button_pressed = Signal()
    quick_mode_changed = Signal(str)
    stream_start_clicked = Signal()
    stream_stop_clicked = Signal()
    settings_button_clicked = Signal()
    done_button_clicked = Signal()
    close_button_clicked = Signal()
    text_changed_signal = Signal(str)  # Signal about a text change

    def __init__(self, parent=None):
        super().__init__(parent)
        self.logger = logging.getLogger(__name__)
        # Protection against programmatic clearing of the text during active streaming
        self._prevent_clear_during_stream = False
        self._stream_running = False
        self._pause_available = False
        self._pause_active = False
        self._quick_selection_state = None
        self.message_mode = False
        self._init_ui()

    def retranslate_ui(self):
        self.settings_button.setToolTip(self.tr("Открыть настройки распознавания"))
        self._translate_actions()
        self.set_pause_state(
            available=self._pause_available,
            paused=self._pause_active,
        )
        self.quick_mode_button.setAccessibleName(
            self.tr("Переключить режим распознавания")
        )
        if self._quick_selection_state is not None:
            self.set_quick_selection_state(self._quick_selection_state)
        self.stream_indicator_button.setToolTip(self.tr("Активировать режим стриминга"))
        self.stream_stop_button.setToolTip(
            self.tr("Остановить потоковое распознавание")
        )
        self.text_edit.setPlaceholderText(
            self.tr("Здесь появится распознанный текст...")
        )

    def set_message_mode(self, enabled: bool):
        self.message_mode = enabled
        self._translate_actions()

    def _translate_actions(self):
        done = self.tr("Отправить сообщение агенту (Ctrl+Enter)") if self.message_mode else self.tr(
            "Завершить аннотацию (Ctrl+Enter)")
        close = self.tr("Отменить диктовку без отправки") if self.message_mode else self.tr(
            "Закрыть виджет аннотации, не сохраняя распознанный текст")
        record = self.tr("Начать запись")
        if self.record_button.isChecked():
            record = self.tr("Остановить и проверить текст") if self.message_mode else self.tr("Остановить запись")
        for button, label in ((self.done_button, done), (self.close_button, close), (self.record_button, record)):
            button.setToolTip(label)
            button.setAccessibleName(label)

    def _init_ui(self):
        # Main layout
        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(5)

        # Top part with the button and the sound indicator
        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(5)

        # Record button with an icon
        self.record_button = QPushButton()
        self.record_button.setCheckable(True)
        self.record_button.setFixedSize(20, 20)
        self.record_button.setFocusPolicy(Qt.NoFocus)
        # Set IconSize separately from setFixedSize if the icon should be smaller than the button
        self.record_button.setIconSize(QSize(14, 14))  # Size of the icon itself
        self.record_button.setToolTip(self.tr("Начать запись"))
        self.record_button.clicked.connect(self.record_button_pressed)

        # Pulse animation for the button
        self.pulse_animation = QPropertyAnimation(self.record_button, b"styleSheet")
        self.pulse_animation.setDuration(800)  # Animation duration in ms
        self.pulse_animation.setLoopCount(-1)  # Infinite repetition


        top_layout.addWidget(self.record_button)

        self.pause_button = QPushButton()
        self.pause_button.setCheckable(True)
        self.pause_button.setFixedSize(20, 20)
        self.pause_button.setFocusPolicy(Qt.NoFocus)
        self.pause_button.setIconSize(QSize(14, 14))
        self.pause_button.setStyleSheet(
            """
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border-radius: 10px;
                border: none;
                padding: 0;
            }
            QPushButton:checked {
                background-color: palette(highlight);
            }
            """
        )
        self.pause_button.clicked.connect(self.pause_button_pressed.emit)
        top_layout.addWidget(self.pause_button)
        self.set_pause_state(available=False, paused=False)

        # Compact two-mode switch. Full provider selection and
        # advanced modes remain in the recognition settings.
        self.quick_mode_button = QPushButton()
        self.quick_mode_button.setCheckable(True)
        self.quick_mode_button.setFocusPolicy(Qt.NoFocus)
        self.quick_mode_button.setFixedSize(20, 20)
        self.quick_mode_button.setIconSize(QSize(14, 14))
        self.quick_mode_button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        self.quick_mode_button.setStyleSheet(
            """
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-radius: 10px;
                padding: 0;
            }
            QPushButton:checked {
                background-color: palette(highlight);
                color: palette(highlighted-text);
                border-color: palette(highlight);
            }
            QPushButton:disabled {
                color: palette(mid);
            }
            """
        )
        self.quick_mode_button.clicked.connect(self._on_quick_mode_clicked)
        top_layout.addWidget(self.quick_mode_button)

        # Stream indicator/invitation indicator (replaces the status and a separate start button)
        self.stream_indicator_button = QPushButton()
        self.stream_indicator_button.setFixedSize(20, 20)
        self.stream_indicator_button.setIcon(load_icon("stream_invite.svg"))
        self.stream_indicator_button.setIconSize(QSize(14, 14))
        self.stream_indicator_button.setToolTip(self.tr("Активировать режим стриминга"))
        self.stream_indicator_button.setStyleSheet("""
            QPushButton { background-color: transparent; border: none; }
        """)
        self.stream_indicator_button.clicked.connect(self._on_stream_indicator_clicked)
        self.stream_indicator_animation = QPropertyAnimation(
            self.stream_indicator_button, b"styleSheet"
        )
        self.stream_indicator_animation.setDuration(900)
        self.stream_indicator_animation.setLoopCount(-1)

        self.stream_stop_button = QPushButton()
        self.stream_stop_button.setFixedSize(20, 20)
        self.stream_stop_button.setIcon(load_icon("stop.svg"))
        self.stream_stop_button.setIconSize(QSize(14, 14))
        self.stream_stop_button.setToolTip(
            self.tr("Остановить потоковое распознавание")
        )
        self.stream_stop_button.clicked.connect(self.stream_stop_clicked.emit)

        # Streaming indicators: chunk counter
        self.stream_chunks_label = QLabel("0")
        self.stream_chunks_label.setFixedWidth(24)

        top_layout.addWidget(self.stream_indicator_button)
        top_layout.addWidget(self.stream_chunks_label)
        self.audio_vis = WaveformSpectrumWidget(self)
        self.audio_vis.setFixedHeight(25)
        self.audio_vis.setFixedWidth(130)
        top_layout.addWidget(self.audio_vis)

        # Settings button
        self.settings_button = QPushButton()
        self.settings_button.setFixedSize(20, 20)
        self.settings_button.setFocusPolicy(Qt.NoFocus)
        self.settings_button.setIcon(load_icon("settings_va.svg"))
        self.settings_button.setIconSize(QSize(14, 14))
        self.settings_button.setStyleSheet("""
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border-radius: 10px;
                border: none;
            }
        """)
        self.settings_button.clicked.connect(self.settings_button_clicked)
        top_layout.addWidget(self.settings_button)

        # Done button
        self.done_button = QPushButton()
        self.done_button.setFixedSize(20, 20)
        self.done_button.setIcon(load_icon("action_done.svg"))
        self.done_button.setIconSize(QSize(14, 14))
        self.done_button.setStyleSheet("""
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border-radius: 10px;
                border: none;
            }
        """)

        # Close button
        self.close_button = QPushButton()
        self.close_button.setFixedSize(20, 20)
        self.close_button.setIcon(load_icon("close_va.svg"))
        self.close_button.setIconSize(QSize(14, 14))
        self.close_button.setStyleSheet("""
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border-radius: 10px;
                border: none;
            }
        """)
        self.done_button.clicked.connect(self.done_button_clicked.emit)
        top_layout.addWidget(self.done_button)

        self.close_button.clicked.connect(self.close_button_clicked.emit)
        top_layout.addWidget(self.close_button)

        # Text field for displaying and editing the recognized text
        self.text_edit = QTextEdit()
        self.text_edit.setAcceptRichText(False)
        self._error_state = False
        self._apply_text_edit_style()
        self.text_edit.setVisible(False)  # Initially hide the text field
        self.text_edit.textChanged.connect(self._on_text_changed)
        self.text_edit.installEventFilter(self)

        main_layout.addLayout(top_layout)
        main_layout.addWidget(self.text_edit, 1)
        self.setLayout(main_layout)

        self.setMinimumHeight(40)
        self.resize(300, 40)

        self._update_record_button_style(False)
        self.retranslate_ui()

    def set_stream_controls_visible(self, visible: bool):
        self.stream_indicator_button.setVisible(visible)
        self.stream_chunks_label.setVisible(visible)

    def set_quick_selection_state(self, state) -> None:
        """Render effective/pending state without owning persistence."""

        self._quick_selection_state = state
        requested = state.requested_option
        pending = state.pending_option
        alternatives = tuple(
            option
            for option in state.options
            if option.settings_value != requested.settings_value
        )
        available_target = next(
            (option for option in alternatives if option.available),
            None,
        )

        self.quick_mode_button.blockSignals(True)
        try:
            self.quick_mode_button.setText("")
            self.quick_mode_button.setIcon(
                load_icon(self._quick_option_icon(requested))
            )
            self.quick_mode_button.setChecked(
                requested.settings_value == "streaming"
            )
            self.quick_mode_button.setEnabled(available_target is not None)
        finally:
            self.quick_mode_button.blockSignals(False)

        if pending is not None:
            status = self.tr(
                "Текущий сеанс распознавания: {current}. Следующий сеанс: {pending}."
            ).format(
                current=self._quick_option_text(state.effective_option),
                pending=self._quick_option_text(pending),
            )
        else:
            location = (
                self.tr("локально")
                if state.effective_option.transport == "local"
                else self.tr("в облаке")
            )
            status = self.tr(
                "Текущий режим: {current}. Обработка выполняется {location}."
            ).format(
                current=self._quick_option_text(state.effective_option),
                location=location,
            )
        if available_target is not None:
            status += self.tr(" Нажмите, чтобы выбрать {target}.").format(
                target=self._quick_option_text(
                    available_target,
                    compact=True,
                )
            )
        elif alternatives:
            reasons = "; ".join(
                option.unavailable_reason
                for option in alternatives
                if option.unavailable_reason
            )
            if reasons:
                status += self.tr(" Переключение недоступно: {reason}").format(
                    reason=reasons
                )
        self.quick_mode_button.setToolTip(status)
        self.quick_mode_button.setAccessibleName(
            self.tr("Режим распознавания: {mode}").format(
                mode=self._quick_option_text(requested)
            )
        )
        self.quick_mode_button.setAccessibleDescription(status)

    @staticmethod
    def _quick_option_icon(option) -> str:
        if option.settings_value == "streaming":
            return "stream_active.svg"
        return "stream_invite.svg"

    def _quick_option_text(self, option, *, compact: bool = False) -> str:
        if option.settings_value == "streaming":
            mode = self.tr("Live")
        else:
            mode = self.tr("Batch")
        if compact:
            return mode
        provider = {
            "vosk": "Vosk",
            "yandex": "Yandex",
            "google": "Google",
            "openai": "OpenAI",
        }.get(
            str(option.provider_id or "").strip().lower(),
            str(option.provider_id or "").strip(),
        )
        return self.tr("{provider} · {mode}").format(
            provider=provider,
            mode=mode,
        )

    def _on_quick_mode_clicked(self, _checked: bool = False) -> None:
        state = self._quick_selection_state
        if state is None:
            return
        requested = state.requested_option
        target = next(
            (
                option
                for option in state.options
                if option.settings_value != requested.settings_value
                and option.available
            ),
            None,
        )
        if target is None:
            self.set_quick_selection_state(state)
            return
        self.quick_mode_changed.emit(target.settings_value)

    def eventFilter(self, obj, event):
        if not isinstance(event, QEvent):
            return False
        if obj is self.text_edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if modifiers & Qt.KeyboardModifier.ControlModifier:
                    logger.debug(
                        self.tr(
                            "Нажат Ctrl+Enter в текстовом поле, завершаем аннотацию."
                        )
                    )
                    self.done_button_clicked.emit()
                    return True
                return False
        return False

    def _on_text_changed(self):
        text = self.text_edit.toPlainText()
        if len(text) > DEFAULT_MAX_TRANSCRIPT_CHARS:
            text = text[:DEFAULT_MAX_TRANSCRIPT_CHARS]
            self.text_edit.blockSignals(True)
            try:
                self.text_edit.setPlainText(text)
            finally:
                self.text_edit.blockSignals(False)
        self.text_changed_signal.emit(text)
        self.logger.debug(
            "voice_annotation_view: text changed, chars=%d",
            len(text),
        )

    def get_current_text(self) -> str:
        return self.text_edit.toPlainText()

    def set_current_text(self, text: str):
        text = str(text or "")[:DEFAULT_MAX_TRANSCRIPT_CHARS]
        # Prevent a recursive call if the text is the same
        try:
            current = self.text_edit.toPlainText()
            if current == text:
                return
            # During streaming, do not clear the field programmatically if it already has content
            if (
                self._prevent_clear_during_stream
                and (not text or not text.strip())
                and current
                and current.strip()
            ):
                return
            self.text_edit.setPlainText(text)
            self.text_set.emit(text)
        except Exception:
            self.text_edit.setPlainText(text)
            try:
                self.text_set.emit(text)
            except Exception:
                pass

    def set_placeholder_text(self, text: str):
        self.text_edit.setPlaceholderText(text)

    def show_text_edit(self, show: bool):
        self.text_edit.setVisible(show)
        if show:
            self.text_edit.setMinimumHeight(
                60
            )  # Minimum height for the text field
            self.setMinimumHeight(100)  # Overall minimum height of the View
            # Allow the widget to expand vertically
            self.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding
            )
        else:
            self.text_edit.setMinimumHeight(0)
            self.setMinimumHeight(40)
            # Restore the default size policy or a fixed one
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        # Update the geometry of the View itself and of its parent via QTimer
        QTimer.singleShot(0, self._adjust_size_and_parent)

    def _adjust_size_and_parent(self):
        """Adjusts the size of the current widget and its parent."""
        self.adjustSize()
        parent = self.parentWidget()
        if parent:
            parent.adjustSize()

    def _on_stream_indicator_clicked(self):
        if self._stream_running:
            self.stream_stop_clicked.emit()
        else:
            self.stream_start_clicked.emit()

    def reset_ui(self):
        """Resets the View interface elements to their initial state."""
        logger.debug(self.tr("Resetting VoiceAnnotationView UI."))
        self.show_text_edit(
            False
        )  # Hide the text field and return to the compact size
        self.text_edit.clear()  # Clear the text field
        self._update_record_button_style(
            is_recording=False
        )  # Return the button to the "not recording" state
        self.set_pause_state(available=False, paused=False)
        # Reset the streaming indicators
        self.set_stream_status(False)
        if hasattr(self, "stream_chunks_label"):
            self.stream_chunks_label.setText("0")

    def set_stream_status(self, running: bool):
        # Flag to protect against clearing during an active stream
        self._prevent_clear_during_stream = bool(running)
        self._stream_running = bool(running)
        try:
            if running:
                self.stream_indicator_button.setIcon(load_icon("stream_active.svg"))
                pulse_start = """
                    QPushButton {
                        background-color: rgba(255, 255, 255, 80);
                        border-radius: 10px;
                        border: none;
                    }
                """
                pulse_end = """
                    QPushButton {
                        background-color: rgba(255, 255, 255, 160);
                        border-radius: 10px;
                        border: none;
                    }
                """
                self.stream_indicator_animation.setStartValue(pulse_start)
                self.stream_indicator_animation.setEndValue(pulse_end)
                self.stream_indicator_animation.start()
                self.stream_indicator_button.setStyleSheet(pulse_start)
                self.stream_indicator_button.setToolTip(self.tr("Стриминг активен"))
            else:
                self.stream_indicator_animation.stop()
                self.stream_indicator_button.setIcon(load_icon("stream_invite.svg"))
                self.stream_indicator_button.setStyleSheet(
                    "QPushButton { background-color: transparent; border: none; }"
                )
                self.stream_indicator_button.setToolTip(
                    self.tr("Активировать режим стриминга")
                )
        except Exception:
            pass

    def _apply_text_edit_style(self):
        if self._error_state:
            self.text_edit.setStyleSheet("""
                QTextEdit {
                    background-color: palette(base);
                    color: palette(text);
                    border: 1px solid rgba(255, 0, 0, 180);
                    border-radius: 4px;
                    padding: 4px;
                }
            """)
        else:
            self.text_edit.setStyleSheet("""
                QTextEdit {
                    background-color: palette(base);
                    color: palette(text);
                    border: 1px solid palette(dark);
                    border-radius: 4px;
                    padding: 4px;
                }
            """)

    def set_error_state(self, has_error: bool):
        self._error_state = bool(has_error)
        self._apply_text_edit_style()

    def set_stream_chunks(self, count: int):
        self.stream_chunks_label.setText(str(count))
        # self.status_label.setText("")    # Clear the status label
        # Resetting of icons or other elements can be added if they change

    def set_pause_state(self, *, available: bool, paused: bool) -> None:
        self._pause_available = bool(available)
        self._pause_active = bool(paused and available)
        self.pause_button.blockSignals(True)
        try:
            self.pause_button.setEnabled(self._pause_available)
            self.pause_button.setChecked(self._pause_active)
            if self._pause_active:
                self.pause_button.setIcon(load_icon("play.svg"))
                tooltip = self.tr("Продолжить запись")
            else:
                self.pause_button.setIcon(load_icon("pause.svg"))
                tooltip = self.tr("Приостановить запись")
            self.pause_button.setToolTip(tooltip)
            self.pause_button.setAccessibleName(tooltip)
        finally:
            self.pause_button.blockSignals(False)

    def _update_record_button_style(self, is_recording: bool):
        if is_recording:
            self.record_button.setChecked(True)
            # Use QIcon for the recording state
            self.record_button.setIcon(load_icon("record_stop.svg"))
            self._translate_actions()
            record_icon_style = """
                QPushButton {
                    /* background-color: #ff4444; */
                    border-radius: 10px;
                    border: none;
                    /* image: url(:/icons/record_stop.svg); --- Управляется через setIcon */
                }
                QPushButton:hover {
                    /* background-color: #ff6666; */
                }
            """
            self.record_button.setStyleSheet(record_icon_style)

            pulse_start_style = """
                QPushButton {
                    /* background-color: #ff4444; */
                    border-radius: 10px;
                    border: none;
                    /* image: url(:/icons/record_stop.svg); */
                }
            """
            pulse_end_style = """
                QPushButton {
                    /* background-color: #990000; */ /* Затемненный для пульсации */
                    border-radius: 10px;
                    border: none;
                    /* image: url(:/icons/record_stop.svg); */
                }
            """
            self.pulse_animation.setStartValue(pulse_start_style)
            self.pulse_animation.setEndValue(pulse_end_style)
            self.pulse_animation.start()
        else:
            self.record_button.setChecked(False)
            # Use QIcon for the NOT recording state
            self.record_button.setIcon(load_icon("record_start.svg"))
            self._translate_actions()
            self.pulse_animation.stop()  # Stop the animation
            initial_record_icon_style = """
                QPushButton {
                    background-color: palette(button);
                    color: palette(button-text);
                    border-radius: 10px;
                    border: none;
                }
            """
            self.record_button.setStyleSheet(initial_record_icon_style)

    def set_sound_level(self, level: int):
        try:
            normalized = float(level)
        except (TypeError, ValueError):
            normalized = 0.0
        if normalized <= 0.0:
            self.audio_vis.set_samples(())

    def set_audio_waveform(self, samples) -> None:
        self.audio_vis.set_samples(samples)

    def set_audio_ring_buffer(self, buffer) -> None:
        self.audio_vis.set_ring_buffer(buffer)

    def get_text_edit_widget(self):
        return self.text_edit

    def clear_text_edit(self):
        """Clears the text field."""
        self.text_edit.clear()


# Usage example, if only the View needs to be run
if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)
    view = VoiceAnnotationView()
    view.show()
    sys.exit(app.exec())
