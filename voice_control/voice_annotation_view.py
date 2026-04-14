import logging
from gui.assets import load_icon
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
from voice_control.ui.waveform_widget import WaveformSpectrumWidget


logger = logging.getLogger(__name__)


class VoiceAnnotationView(QWidget):
    text_set = Signal(str)
    record_button_pressed = Signal()
    stream_start_clicked = Signal()
    stream_stop_clicked = Signal()
    settings_button_clicked = Signal()
    done_button_clicked = Signal()
    close_button_clicked = Signal()
    text_changed_signal = Signal(str)  # Сигнал об изменении текста

    def __init__(self, parent=None):
        super().__init__(parent)
        self.logger = logging.getLogger(__name__)
        # Защита от программного очищения текста во время активного стриминга
        self._prevent_clear_during_stream = False
        self._stream_running = False
        self._init_ui()

    def retranslate_ui(self):
        self.settings_button.setToolTip(self.tr("Открыть настройки распознавания"))
        self.done_button.setToolTip(self.tr("Завершить аннотацию (Ctrl+Enter)"))
        self.close_button.setToolTip(
            self.tr("Закрыть виджет аннотации не сохраняя результат")
        )
        self.record_button.setToolTip(self.tr("Начать запись"))
        self.stream_indicator_button.setToolTip(self.tr("Активировать режим стриминга"))
        self.stream_stop_button.setToolTip(
            self.tr("Остановить потоковое распознавание")
        )
        self.text_edit.setPlaceholderText(
            self.tr("Здесь появится распознанный текст...")
        )

    def _init_ui(self):
        # Основной макет
        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(5)

        # Верхняя часть с кнопкой и индикатором звука
        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(5)

        # Кнопка записи с иконкой
        self.record_button = QPushButton()
        self.record_button.setCheckable(True)
        self.record_button.setFixedSize(20, 20)
        self.record_button.setFocusPolicy(Qt.NoFocus)
        # Устанавливаем IconSize отдельно от setFixedSize, если иконка должна быть меньше кнопки
        self.record_button.setIconSize(QSize(14, 14))  # Размер самой иконки
        self.record_button.setToolTip(self.tr("Начать запись"))
        self.record_button.clicked.connect(self.record_button_pressed)

        # Анимация пульсации для кнопки
        self.pulse_animation = QPropertyAnimation(self.record_button, b"styleSheet")
        self.pulse_animation.setDuration(800)  # Длительность анимации в мс
        self.pulse_animation.setLoopCount(-1)  # Бесконечное повторение

        self._update_record_button_style(False)  # Начальное состояние - не запись

        top_layout.addWidget(self.record_button)

        # Индикатор/индикатор-приглашение стрима (замена статуса и отдельной кнопки старта)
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

        # Индикаторы стриминга: счётчик чанков
        self.stream_chunks_label = QLabel("0")
        self.stream_chunks_label.setFixedWidth(24)

        top_layout.addWidget(self.stream_indicator_button)
        top_layout.addWidget(self.stream_chunks_label)
        self.audio_vis = WaveformSpectrumWidget(self)
        self.audio_vis.setFixedHeight(25)
        self.audio_vis.setFixedWidth(130)
        top_layout.addWidget(self.audio_vis)

        # Кнопка Настройки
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

        # Кнопка Готово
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

        # Кнопка Закрыть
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

        # Текстовое поле для отображения и редактирования распознанного текста
        self.text_edit = QTextEdit()
        self._error_state = False
        self._apply_text_edit_style()
        self.text_edit.setVisible(False)  # Изначально скрываем текстовое поле
        self.text_edit.textChanged.connect(self._on_text_changed)
        self.text_edit.installEventFilter(self)

        main_layout.addLayout(top_layout)
        main_layout.addWidget(self.text_edit, 1)
        self.setLayout(main_layout)

        self.setMinimumHeight(40)  # Начальная высота
        self.resize(300, 40)  # Начальный размер

        self.retranslate_ui()

    def set_stream_controls_visible(self, visible: bool):
        self.stream_indicator_button.setVisible(visible)
        self.stream_chunks_label.setVisible(visible)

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
        self.text_changed_signal.emit(text)
        preview = text[:10].replace("\n", " ")
        self.logger.debug(
            f"voice_annotation_view: Текст в View изменен, len={len(text)}, preview='{preview}'"
        )

    def get_current_text(self) -> str:
        return self.text_edit.toPlainText()

    def set_current_text(self, text: str):
        # Предотвращаем рекурсивный вызов, если текст тот же
        try:
            current = self.text_edit.toPlainText()
            if current == text:
                return
            # Во время стриминга не очищаем поле программно, если уже есть содержимое
            if (
                self._prevent_clear_during_stream
                and (not text or not text.strip())
                and current
                and current.strip()
            ):
                return
            self.text_edit.setText(text)
            self.text_set.emit(text)
        except Exception:
            self.text_edit.setText(text)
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
            )  # Минимальная высота для текстового поля
            self.setMinimumHeight(100)  # Общая минимальная высота View
            # Разрешаем виджету расширяться по вертикали
            self.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding
            )
        else:
            self.text_edit.setMinimumHeight(0)
            self.setMinimumHeight(40)  # Компактный размер
            # Возвращаем политику размеров по умолчанию или фиксированную
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        # Обновляем геометрию самого View и его родителя через QTimer
        QTimer.singleShot(0, self._adjust_size_and_parent)

    def _adjust_size_and_parent(self):
        """Корректирует размер текущего виджета и его родителя."""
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
        """Сбрасывает элементы интерфейса View к их начальному состоянию."""
        logger.debug(self.tr("Resetting VoiceAnnotationView UI."))
        self.show_text_edit(
            False
        )  # Скрываем текстовое поле и возвращаем компактный размер
        self.text_edit.clear()  # Очищаем текстовое поле
        self._update_record_button_style(
            is_recording=False
        )  # Возвращаем кнопку в состояние "не запись"
        # Сброс стриминговых индикаторов
        self.set_stream_status(False)
        if hasattr(self, "stream_chunks_label"):
            self.stream_chunks_label.setText("0")

    def set_stream_status(self, running: bool):
        # Флаг для защиты от очистки во время активного стрима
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
        # self.status_label.setText("")    # Очищаем метку статуса
        # Можно добавить сброс иконок или других элементов, если они меняются

    def _update_record_button_style(self, is_recording: bool):
        if is_recording:
            self.record_button.setChecked(True)
            # Используем QIcon для состояния записи
            self.record_button.setIcon(load_icon("record_stop.svg"))
            self.record_button.setToolTip(self.tr("Остановить запись"))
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
            # Используем QIcon для состояния НЕ записи
            self.record_button.setIcon(load_icon("record_start.svg"))
            self.record_button.setToolTip(self.tr("Начать запись"))
            self.pulse_animation.stop()  # Останавливаем анимацию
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
        pass

    def get_text_edit_widget(self):
        return self.text_edit

    def clear_text_edit(self):
        """Очищает текстовое поле."""
        self.text_edit.clear()


# Пример использования, если нужно запустить только View
if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)
    view = VoiceAnnotationView()
    view.show()
    sys.exit(app.exec())
