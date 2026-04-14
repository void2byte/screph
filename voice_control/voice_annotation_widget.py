#!/usr/bin/env python3
"""
Виджет для голосовой аннотации выделенных областей экрана.
Позволяет записать звук, распознать его и отредактировать полученный текст.
"""

import os
import sys
import logging
from datetime import datetime
from typing import Optional, Dict, Any

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QSizePolicy,
    QMessageBox,
)
from PySide6.QtGui import QColor, QPalette, QIcon, QFont, QFocusEvent, QShowEvent
from PySide6.QtCore import Qt, QTimer, QSize, Signal, QPropertyAnimation, QPoint, QRect

if __package__ is None or __package__ == "":
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _root not in sys.path:
        sys.path.insert(0, _root)

# Импортируем RecognitionWorker из нового файла
# Удалено: RecognitionWorker больше не используется напрямую в виджете
from voice_control.voice_annotation_view import VoiceAnnotationView
from voice_control.voice_annotation_model import VoiceAnnotationModel

# Импортируем наши модули
from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer
from voice_control.recognizers.vosk_recognizer import VoskSpeechRecognizer

from voice_control.recognizer_loader.yandex_loader import (
    load_yandex_recognizer,
    load_yandex_backend_recognizer,
)
from voice_control.recognizer_loader.google_loader import load_google_recognizer
from voice_control.recognizer_loader.openai_loader import load_openai_recognizer
from voice_control.recognizer_loader.vosk_loader import load_vosk_recognizer

from voice_control.microphone.qt_audio_capture import QtAudioCapture
from settings_modules.settings_manager import SettingsManager
from voice_control.utils import get_voice_control_config
from voice_control.streaming.voice_streaming_controller import VoiceStreamingController
from voice_control.core.recognition_controller import RecognitionController

from voice_control.ui.yandex_credentials_notifier import (
    check_and_notify as notify_yandex_credentials,
)
from voice_control.utils.widget_positioning import WidgetPositioningHelper
from voice_control.utils.focus_handler import FocusHandler
from voice_control.utils.commit_policy import CommitPolicy
from voice_control.utils.visibility_manager import VisibilityManager
from voice_control.utils.streaming_transcript import StreamingTranscriptAccumulator
from voice_control.utils.ui_state_controller import UiStateController
from voice_control.utils.recognizer_loader import RecognizerLoader
from voice_control.utils.monetization_adapter import MonetizationAdapter
from utils.app_paths import get_runtime_file

# Настройка логирования
logger = logging.getLogger(__name__)


# НЕОБХОДИМО ИСПРАВИТЬ ИНИЦИАЛИЗАЦИЮ SpeechRecognizer
class VoiceAnnotationWidget(QWidget):
    """
    Виджет для голосовой аннотации выделенных областей.
    По сути, теперь это Контроллер (или ViewModel), который управляет VoiceAnnotationView и VoiceAnnotationModel.
    """

    # Сигнал для отправки готового текста аннотации
    annotation_ready = Signal(str)
    recognition_finished = Signal(str)
    recognition_error = Signal(str)

    def __init__(self, parent=None):
        logger.info("VoiceAnnotationWidget.__init__: Initializing...")
        """
        Инициализация виджета голосовой аннотации.
        
        Args:
            parent: Родительский виджет
        """
        super().__init__(parent)
        # Экземплярный логгер для совместимости с контроллерами, ожидающими self.logger
        self.logger = logger

        # Флаг, чтобы не показывать уведомление о креденшлах многократно
        self._credentials_notified = False

        # Конфигурация поведения UI (читается из локального менеджера voice_control)
        self._config_helper = get_voice_control_config()
        # Делегируем управление политикой потери фокуса отдельному хендлеру
        self.focus_handler = FocusHandler(self, self._config_helper)
        self.focus_handler.load_settings()

        self.settings_manager = SettingsManager.instance()
        self.monetization_service = None
        self.settings_dialog = None  # Инициализируем диалог настроек
        self.settings_window = None
        self._opening_settings_in_progress = (
            False  # Флаг для предотвращения дублирования открытия настроек
        )
        self._recognizer_warning_shown = (
            False  # Флаг: диалог об отсутствии распознавателя уже показан
        )
        self._recognizer_load_attempted = False

        # Позволяем виджету изменять размер по вертикали
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding
        )

        # Создаем Модель (Model)
        self.model = VoiceAnnotationModel(self)
        self._load_voice_settings()  # Явный вызов загрузки настроек

        # Создаем Представление (View)
        self.view = VoiceAnnotationView(self)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self.view)
        self.setLayout(main_layout)

        self.view.record_button_pressed.connect(self._toggle_recording)
        self.view.settings_button_clicked.connect(self._on_settings_button_clicked)
        self.recognition_error.connect(self._show_runtime_recognition_error_dialog)

        # Эмитируем recognition_finished только для финальных непустых текстов
        self.view.text_set.connect(self._on_view_text_set_emit_if_final)
        self.view.done_button_clicked.connect(self._finalize_annotation)
        self.view.close_button_clicked.connect(self._on_close_clicked)
        self.view.text_changed_signal.connect(self._on_view_text_changed)

        # Подключаем сигналы от Модели к методам обновления View
        self.model.text_changed.connect(self.view.set_current_text)
        self.model.is_recording_changed.connect(self._on_model_is_recording_changed)
        self.model.is_recognizing_changed.connect(self._on_model_is_recognizing_changed)
        self.model.error_message_changed.connect(self._on_model_error_message_changed)

        # Создаем объект для захвата звука
        self.audio_capture = QtAudioCapture()

        # Инициализируем контроллеры (стрим и распознавание)
        self.streaming_controller = VoiceStreamingController(
            audio_capture=self.audio_capture,
            get_recognizer=lambda: self.recognizer,
            view=self.view,
            model=self.model,
        )
        # Настроим тайминг чанков стрима из настроек, если указан
        try:
            target_ms = int(
                self.settings_manager.get_setting(
                    "voice_recognition.streaming.target_chunk_ms", 400
                )
            )
            self.streaming_controller.set_target_chunk_ms(target_ms)
            logger.info(
                self.tr(
                    "Стрим: целевой размер чанка установлен из настроек: {} мс"
                ).format(target_ms)
            )
        except Exception:
            pass
        # Стрим: подключаем обработчик финальных обновлений
        try:
            if hasattr(self.streaming_controller, "_events"):
                self.streaming_controller._events.final.connect(
                    self._on_streaming_final_update
                )
        except Exception:
            pass
        self.recognition_controller = RecognitionController(
            owner_widget=self,
            get_recognizer=lambda: self.recognizer,
            view=self.view,
            model=self.model,
        )

        # Создаем распознаватель речи
        self.recognizer = None
        # Стриминг теперь управляется VoiceStreamingController

        # Удерживаем виджет в пределах окна-родителя и корректируем позицию при изменениях
        try:
            self._placement_helper = WidgetPositioningHelper.install(self)
        except Exception:
            self._placement_helper = None

        # Контроллер состояния UI и аккумулирование текста стриминга
        self.ui_state = UiStateController()
        self._stream_acc = StreamingTranscriptAccumulator()

        # Флаг записи
        self.is_recording = False

        # Флаг для отложенного закрытия виджета
        self._finalize_after_recognition = False

        # Сглаживание уровня звука теперь обрабатывается в SoundLevelController

        # Таймер для автоматической остановки записи по достижении максимальной длительности
        self.recording_timer = QTimer()
        self.recording_timer.setSingleShot(True)
        self.recording_timer.timeout.connect(self.stop_recording)

        # Файл для записи
        temp_wav_path = get_runtime_file("voice_control", "temp_recording.wav")
        temp_wav_path.parent.mkdir(parents=True, exist_ok=True)
        self.temp_wav_file = str(temp_wav_path)

        # Подключаем стриминговые кнопки теперь, когда контроллеры и audio_capture готовы
        try:
            if hasattr(self.view, "stream_start_clicked"):
                self.view.stream_start_clicked.connect(
                    self.streaming_controller.start_streaming
                )
                logger.debug(self.tr("Кнопка старта стриминга подключена."))
            else:
                logger.warning(
                    self.tr("Сигнал stream_start_clicked отсутствует в View.")
                )
        except Exception as e:
            logger.error(
                self.tr("Не удалось подключить кнопку старта стриминга: {}").format(e),
                exc_info=True,
            )

        try:
            if hasattr(self.view, "stream_stop_clicked"):
                self.view.stream_stop_clicked.connect(
                    self.streaming_controller.stop_streaming
                )
                logger.debug(self.tr("Кнопка остановки стриминга подключена."))
            else:
                logger.warning(
                    self.tr("Сигнал stream_stop_clicked отсутствует в View.")
                )
        except Exception as e:
            logger.error(
                self.tr("Не удалось подключить кнопку остановки стриминга: {}").format(
                    e
                ),
                exc_info=True,
            )

        # Подключаем сигнал окончания записи
        self.audio_capture.recording_stopped.connect(self._on_recording_stopped)

        # Вызываем retranslate_ui в конце инициализации
        self.retranslate_ui()

    def start_recording_and_show(self):
        """Показывает виджет и начинает запись, если она еще не идет."""
        self.show()
        if not self.model.is_recording:
            self._toggle_recording()

    def open_as_window(self, stay_on_top: bool = False):
        self.setParent(None)
        flags = Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        if stay_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(self.tr("Голосовая аннотация"))
        self.show()
        try:
            geo = QApplication.primaryScreen().availableGeometry()
            w = max(self.width(), 380)
            h = max(self.height(), 160)
            x = geo.center().x() - w // 2
            y = geo.center().y() - h // 3
            self.setGeometry(QRect(x, y, w, h))
        except Exception:
            pass

    def _on_settings_button_clicked(self):
        streaming_selected = self._is_streaming_mode_selected()
        if self.model.is_recording or streaming_selected:
            self._toggle_recording()
        self.open_settings_dialog()

    def retranslate_ui(self):
        """Обновляет переводы интерфейса."""
        # Обновляем переводы в представлении
        if hasattr(self.view, "retranslate_ui"):
            self.view.retranslate_ui()

        # Обновляем переводы в модели, если необходимо
        if hasattr(self.model, "retranslate_ui"):
            self.model.retranslate_ui()

    def _is_streaming_mode_selected(self) -> bool:
        """Определяет, выбран ли режим Streaming по настройкам.

        Использует локальный конфиг voice_control_config.json.
        """
        try:
            # Сначала пробуем из локального конфига
            recognizer_type = self._config_helper.get(
                "voice_recognition.recognizer_type", "vosk"
            )

            if recognizer_type == "vosk":
                # Проверяем настройку mode для Vosk из локального конфига
                vosk_settings = (
                    self._config_helper.get("voice_recognition.vosk", {}) or {}
                )
                mode = vosk_settings.get("mode", "batch")
                logger.debug(f"_is_streaming_mode_selected: vosk mode={mode}")
                return mode == "streaming"

            elif recognizer_type == "yandex":
                yandex_settings = (
                    self._config_helper.get("voice_recognition.yandex", {}) or {}
                )
                if yandex_settings.get("use_backend", False):
                    return False
                return yandex_settings.get("mode") == "streaming"

            return False
        except Exception as e:
            logger.warning(f"_is_streaming_mode_selected: ошибка чтения конфига: {e}")
            return False

    def _on_view_text_changed(self, text: str):
        """Обработка изменения текста в представлении. Обновляет модель."""
        logger.debug(
            self.tr("Текст в View изменен: '{}...'. Обновляем модель.").format(
                text[:50]
            )
        )
        self.model.current_text = text

    def _on_view_text_set_emit_if_final(self, text: str):
        """Пробрасывает recognition_finished только для непустого финального текста.
        Избегает эмиссии при очистке поля (mode=2: копировать, очистить и скрыть) и при плейсхолдерах.
        """
        try:
            if not text or not text.strip():
                return
            # Эмитируем при активном распознавании (SDK) или в режиме стриминга
            if self.model.is_recognizing or self._is_streaming_mode_selected():
                self.recognition_finished.emit(text.strip())
        except Exception:
            pass

    def _on_streaming_final_update(self, texts):
        """Обновляет полный текст сессии стриминга и пробрасывает его в документ/инфопанель."""
        try:
            if not texts:
                return
            full_text = self._stream_acc.update_and_get(texts)
            if not full_text:
                return
            # Отображаем полный текст в VA
            self.model.current_text = full_text
            self.ui_state.ensure_text_visible(self.view, min_height=150)
            self.view.set_current_text(full_text)
            # Не отправляем промежуточные результаты в документ/инфопанель.
            # Отправка выполняется только при явном завершении (кнопка "Готово" или принудительная финализация).
        except Exception:
            pass

    # НОВЫЕ СЛОТЫ ДЛЯ СИГНАЛОВ МОДЕЛИ
    def _on_model_is_recording_changed(self, is_recording: bool):
        logger.debug(
            self.tr("Модель: is_recording изменился на {}").format(is_recording)
        )
        self.view._update_record_button_style(is_recording)
        if not is_recording:
            if self.recording_timer.isActive():
                self.recording_timer.stop()
        else:
            if self.model.max_duration_sec is None:
                logger.warning(
                    "max_duration_sec is None, attempting to reload settings."
                )
                self._load_voice_settings()

            # Проверяем еще раз после попытки загрузки
            if self.model.max_duration_sec is not None:
                self.recording_timer.start(self.model.max_duration_sec * 1000)
            else:
                logger.error("Failed to load max_duration_sec, using default 300s.")
                self.recording_timer.start(300 * 1000)  # Fallback
        QTimer.singleShot(
            0, self.adjustSize
        )  # Корректируем размер после изменения состояния записи

    def _on_model_is_recognizing_changed(self, is_recognizing: bool):
        logger.debug(
            self.tr("Модель: is_recognizing изменился на {}").format(is_recognizing)
        )
        if is_recognizing:
            self.ui_state.ensure_text_visible(
                self.view, min_height=150, placeholder=self.tr("Распознавание...")
            )
        # Обновление UI может быть более сложным, например, блокировка кнопки записи

    def _on_model_error_message_changed(self, error_message: str):
        logger.debug(
            self.tr("Модель: error_message изменился на '{}'").format(error_message)
        )
        if error_message:  # Если есть сообщение об ошибке
            self.model.current_text = (
                error_message  # Показываем ошибку в текстовом поле
            )
            self.view.show_text_edit(True)
        # Иначе, если error_message пуст, текст не меняем, это может быть просто сброс

    def _load_voice_settings(self):
        """Загрузка настроек голосовой аннотации в Модель."""
        self.model.load_settings()

    def _load_ui_behavior_settings(self) -> None:
        """Загружает настройки поведения UI из конфигурации модуля."""
        try:
            if hasattr(self, "focus_handler") and self.focus_handler:
                self.focus_handler.load_settings()
                return
        except Exception:
            pass
        try:
            value = self._config_helper.get("ui_behavior.auto_hide_on_focus_loss", True)
            self._auto_hide_on_focus_loss = bool(value)
            logger.debug(
                self.tr("Настройка auto_hide_on_focus_loss={}.").format(
                    self._auto_hide_on_focus_loss
                )
            )
            scope_value = self._config_helper.get(
                "ui_behavior.focus_loss_scope", "screen_selector_only"
            )
            self._focus_loss_scope = str(scope_value)
            logger.debug(
                self.tr("Настройка focus_loss_scope='{}'.").format(
                    self._focus_loss_scope
                )
            )
        except Exception as e:
            logger.warning(
                self.tr(
                    "Не удалось загрузить настройку auto_hide_on_focus_loss: {}"
                ).format(e)
            )
            self._auto_hide_on_focus_loss = True
            self._focus_loss_scope = "screen_selector_only"

    def reload_recognizer(self):
        """Перезагружает текущий распознаватель на основе сохраненных настроек."""
        logger.info(self.tr("Перезагрузка распознавателя из-за изменения настроек..."))
        self.load_recognizer()

    def load_recognizer(self):
        """Загружает распознаватель через RecognizerLoader и регистрирует колбэки стриминга."""
        logger.debug(self.tr("Начинаем загрузку распознавателя речи..."))
        self.recognizer = RecognizerLoader.load(
            settings_manager=self.settings_manager,
            model=self.model,
            streaming_controller=self.streaming_controller,
            load_yandex_recognizer_fn=load_yandex_recognizer,
            load_yandex_backend_fn=load_yandex_backend_recognizer,
            load_vosk_fn=load_vosk_recognizer,
            load_openai_fn=load_openai_recognizer,
            load_google_fn=load_google_recognizer,
            yandex_notify_cb=lambda: QTimer.singleShot(
                0, self._yandex_notify_if_needed
            ),
            load_error_cb=lambda message: QTimer.singleShot(
                0, lambda: self._show_recognizer_load_error_dialog(message)
            ),
        )
        self._recognizer_load_attempted = True
        try:
            supports_streaming = bool(
                getattr(self.recognizer, "supports_streaming", False)
            )
        except Exception:
            supports_streaming = False
        try:
            if hasattr(self.view, "set_stream_controls_visible"):
                self.view.set_stream_controls_visible(supports_streaming)
        except Exception:
            pass

    def _show_recognizer_load_error_dialog(self, error_message: str):
        """Показывает пользователю детальную ошибку загрузки распознавателя."""
        if self._opening_settings_in_progress:
            return

        self._recognizer_warning_shown = True

        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Critical)
        msg_box.setWindowTitle(self.tr("Ошибка загрузки распознавателя"))
        msg_box.setText(self.tr("Не удалось загрузить распознаватель речи."))
        msg_box.setInformativeText(error_message)

        open_settings_btn = msg_box.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        msg_box.addButton(QMessageBox.Close)
        msg_box.setDefaultButton(open_settings_btn)

        if self.windowFlags() & Qt.WindowStaysOnTopHint:
            msg_box.setWindowFlags(msg_box.windowFlags() | Qt.WindowStaysOnTopHint)

        msg_box.exec()
        if msg_box.clickedButton() == open_settings_btn:
            QTimer.singleShot(50, self.open_settings_dialog)

    def _build_runtime_recognition_error_summary(
        self, error_message: str
    ) -> tuple[str, str]:
        normalized = str(error_message or "").strip().lower()
        if any(
            token in normalized
            for token in ("quota", "billing", "credit", "credits", "balance", "429")
        ):
            return (
                self.tr("OpenAI Speech: исчерпан лимит"),
                self.tr(
                    "OpenAI отклонил запрос распознавания. Проверьте баланс, кредиты и лимиты проекта."
                ),
            )

        return (
            self.tr("Ошибка распознавания речи"),
            self.tr("Во время распознавания речи произошла ошибка."),
        )

    def _show_runtime_recognition_error_dialog(self, error_message: str):
        if self._opening_settings_in_progress:
            return

        normalized_message = str(error_message or "").strip()
        if not normalized_message:
            return

        title, summary = self._build_runtime_recognition_error_summary(
            normalized_message
        )
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Critical)
        msg_box.setWindowTitle(title)
        msg_box.setText(summary)
        msg_box.setInformativeText(normalized_message)

        open_settings_btn = msg_box.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        msg_box.addButton(QMessageBox.Close)
        msg_box.setDefaultButton(open_settings_btn)

        if self.windowFlags() & Qt.WindowStaysOnTopHint:
            msg_box.setWindowFlags(msg_box.windowFlags() | Qt.WindowStaysOnTopHint)

        msg_box.exec()
        if msg_box.clickedButton() == open_settings_btn:
            QTimer.singleShot(50, self.open_settings_dialog)

    def _yandex_notify_if_needed(self, force: bool = False):
        """Мост для проверки Yandex креденшелов и показа уведомления (вынесено в отдельный модуль)."""
        if self._credentials_notified and not force:
            return
        try:
            shown = notify_yandex_credentials(
                self, self.settings_manager, self.open_settings_dialog
            )
            if shown:
                self._credentials_notified = True
        except Exception as e:
            logger.debug(
                self.tr("Проверка Yandex креденшелов не выполнена: {}").format(e)
            )

    def _on_streaming_error(self, message: str):
        try:
            logger.error(self.tr("Ошибка стриминга: {}").format(message))
            self.model.error_message = self.tr("Ошибка стриминга: {}").format(message)
            self.view.show_text_edit(True)
        except Exception:
            pass

    def open_settings_dialog(self):
        logger.debug(self.tr("Открытие окна настроек распознавания речи..."))

        # Предотвращаем повторный вызов, пока окно открывается
        if self._opening_settings_in_progress:
            logger.debug("open_settings_dialog: уже выполняется, пропускаем")
            return None

        self._opening_settings_in_progress = True
        # 1. Попытка найти главное окно, если мы встроены в него
        try:
            top = self.window()
            if top is not None:
                # Проверяем структуру главного окна (SpeechRecognitionWindow)
                rec_widget = getattr(top, "recognition_widget", None)
                if rec_widget is not None and hasattr(rec_widget, "tab_widget"):
                    settings_tab = getattr(rec_widget, "settings_tab", None)
                    if settings_tab is not None:
                        # Мы в главном окне -> просто переключаем вкладку
                        idx = rec_widget.tab_widget.indexOf(settings_tab)
                        if idx != -1:
                            rec_widget.tab_widget.setCurrentIndex(idx)

                        top.show()
                        top.activateWindow()
                        top.raise_()
                        self._opening_settings_in_progress = False
                        return top
        except Exception as e:
            logger.debug(f"Не удалось переключиться на настройки главного окна: {e}")

        # 2. Управление отдельным окном настроек
        # Проверяем, существует ли уже окно и валидно ли оно
        if self.settings_window is not None:
            try:
                # Проверяем, не удален ли C++ объект
                if not self.settings_window.isVisible():
                    # Если скрыто - показываем
                    self.settings_window.show()

                self.settings_window.activateWindow()
                self.settings_window.raise_()
                self._opening_settings_in_progress = False
                return self.settings_window
            except RuntimeError:
                # Объект удален, сбрасываем ссылку
                self.settings_window = None

        # 3. Создаем новое окно, если не нашли существующего
        from voice_control.ui.speech_recognition_gui import run_speech_recognition_app

        try:
            # Сначала скрываем виджет аннотации, чтобы не мешал фокусу
            if self.isVisible():
                self._was_hidden_for_settings = True
                self.hide()

            self.settings_window = run_speech_recognition_app(
                settings_manager=self.settings_manager
            )

            # Подключаем сигналы для обновления состояния при изменении настроек
            if hasattr(self.settings_window, "settings_tab"):
                st = self.settings_window.settings_tab
                # Yandex specific handlers
                if hasattr(st, "yandex_settings_tab"):
                    st.yandex_settings_tab.use_backend_changed.connect(
                        self.reload_recognizer
                    )

                # General settings applied handler
                if hasattr(st, "settings_applied"):
                    self.settings_window.settings_tab.settings_applied.connect(
                        self._on_settings_applied
                    )

            # Важно: отслеживаем закрытие окна, чтобы очистить ссылку и перезагрузить распознаватель
            # SpeechRecognitionWindow наследуется от QDialog, используем signal finished
            self.settings_window.finished.connect(self._on_settings_closed)

            # Показываем окно и ЯВНО активируем его
            self.settings_window.show()
            self.settings_window.raise_()
            self.settings_window.activateWindow()

            return self.settings_window

        except Exception as e:
            logger.error(
                self.tr("Не удалось открыть окно настроек: {}").format(e), exc_info=True
            )
            self.settings_window = None
            self._opening_settings_in_progress = False  # Сбрасываем флаг при ошибке
            return None

    def _on_settings_closed(self):
        """Обработчик закрытия окна настроек."""
        logger.info(self.tr("Окно настроек закрыто, перезагружаем распознаватель..."))
        self.load_recognizer()
        self.settings_window = None  # Сбрасываем ссылку
        self._opening_settings_in_progress = False  # Сбрасываем флаг
        self._recognizer_warning_shown = False  # Сбрасываем флаг предупреждения

        if getattr(self, "_was_hidden_for_settings", False):
            self.show()
            self.activateWindow()
            self._was_hidden_for_settings = False

    def _toggle_recording(self):
        """Переключение записи звука."""
        streaming_selected = self._is_streaming_mode_selected()
        if not self.model.is_recording:
            if streaming_selected:
                # Запускаем стриминговую сессию вместо обычной записи
                # Сбрасываем накопленный транскрипт для новой сессии
                try:
                    self._stream_acc.clear()
                except Exception:
                    pass
                # Убедимся, что загружен распознаватель с поддержкой стриминга
                try:
                    if not (
                        self.recognizer
                        and getattr(self.recognizer, "supports_streaming", False)
                    ):
                        self.load_recognizer()
                except Exception:
                    pass
                self.streaming_controller.start_streaming()
            else:
                self.start_recording()
        else:
            if streaming_selected:
                self.streaming_controller.stop_streaming()
            else:
                self.stop_recording()

    def start_recording(self):
        """Начало записи звука."""
        logger.info(
            "VoiceAnnotationWidget.start_recording: Attempting to start recording."
        )
        logger.debug(self.tr("Вызван метод start_recording()"))

        # Если по настройкам выбран режим стриминга — делегируем запуск стрима и выходим
        if self._is_streaming_mode_selected():
            try:
                self._stream_acc.clear()
            except Exception:
                pass
            self.streaming_controller.start_streaming()
            return

        # Повторная проверка креденшелов перед стартом записи, чтобы гарантировать показ диалога
        try:
            yandex_type = self.settings_manager.get_setting(
                "voice_recognition.recognizer_type", "vosk"
            )
            if yandex_type == "yandex":
                prev_flag = self._credentials_notified
                self._yandex_notify_if_needed(force=True)
                if not prev_flag and self._credentials_notified:
                    logger.info(
                        self.tr(
                            "Показано уведомление о недостающих креденшелах Yandex."
                        )
                    )
        except Exception:
            pass

        if self.model.is_recording:  # ДОБАВЛЕНА ПРОВЕРКА
            logger.warning(
                self.tr(
                    "VoiceAnnotationWidget.start_recording: Попытка начать запись, когда она уже идет. Игнорируется."
                )
            )
            return

        if self.recognizer is None:
            try:
                self.load_recognizer()
            except Exception as e:
                logger.error(
                    self.tr(
                        "Ошибка при загрузке распознавателя перед стартом записи: {}"
                    ).format(e)
                )
            if self.recognizer is None:
                self._check_recognizer_status()
            return

        try:
            self.model.annotation_emitted_once = False

            # Only clear text if no external text was set (e.g., from adapter)
            # This preserves element descriptions while still allowing normal recording flow
            if not self.model.current_text:
                self.view.clear_text_edit()
            self.ui_state.show_input_mode(self.view)

            self.view.setMinimumHeight(40)
            self.view.resize(self.view.width(), 40)

            devices = self.audio_capture.get_available_devices()
            if not devices:
                logger.error(self.tr("Не найдены микрофоны"))
                return

            if self.audio_capture.start_recording():
                self.model.is_recording = True
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if (
                        runnable
                        and hasattr(runnable, "audio_buffer")
                        and hasattr(self.view, "audio_vis")
                        and hasattr(self.view.audio_vis, "set_ring_buffer")
                    ):
                        self.view.audio_vis.set_ring_buffer(runnable.audio_buffer)
                except Exception:
                    pass

                logger.info(
                    self.tr("Начата запись звука (макс. длительность: {} сек)").format(
                        self.model.max_duration_sec
                    )
                )
            else:
                logger.error(self.tr("Не удалось начать запись"))
        except Exception as e:
            logger.error(self.tr("Ошибка при запуске записи: {}").format(e))

    def stop_recording(self, finalize_after: bool = False):
        """Остановка записи звука."""
        logger.info(
            "VoiceAnnotationWidget.stop_recording: Attempting to stop recording."
        )
        logger.debug(self.tr("Попытка остановить запись..."))
        try:
            if finalize_after:
                self._finalize_after_recognition = True
            if self.recording_timer.isActive():
                self.recording_timer.stop()

            if self.model.is_recording:
                if not self.audio_capture.stop_recording():
                    logger.error(self.tr("audio_capture.stop_recording() не удалось."))
                    self.model.is_recording = False
                    # Форс-остановка runnable на случай рассинхронизации
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            if hasattr(self.view, "audio_vis") and hasattr(
                                self.view.audio_vis, "set_ring_buffer"
                            ):
                                self.view.audio_vis.set_ring_buffer(None)
                        except Exception:
                            pass
                        runnable.stop()
                        logger.warning(
                            self.tr(
                                "Принудительная остановка runnable из stop_recording."
                            )
                        )
                except Exception:
                    pass
            else:
                logger.debug(
                    self.tr(
                        "Запись не была активна, вызов stop_recording проигнорирован для audio_capture."
                    )
                )
                if not self.view.record_button.isChecked():
                    self.model.is_recording = False
                # Доп. страховка: если runnable существует — останавливаем
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            if hasattr(self.view, "audio_vis") and hasattr(
                                self.view.audio_vis, "set_ring_buffer"
                            ):
                                self.view.audio_vis.set_ring_buffer(None)
                        except Exception:
                            pass
                        runnable.stop()
                        logger.warning(
                            self.tr(
                                "Принудительная остановка runnable при неактивном флаге записи."
                            )
                        )
                except Exception:
                    pass

        except Exception as e:
            logger.error(
                self.tr("Ошибка при вызове audio_capture.stop_recording: {}").format(e),
                exc_info=True,
            )
            self.model.is_recording = False

        if self.view.record_button.isChecked():
            self.view.record_button.setChecked(False)
            self.model.is_recording = False

    def _update_button_and_animation_on_stop(self):
        """Вспомогательный метод для обновления UI кнопки и анимации при остановке."""
        self.view._update_record_button_style(False)
        logger.debug(self.tr("UI кнопки и анимация обновлены после остановки записи."))

    def _on_recording_stopped(self):
        """Обработчик сигнала о завершении записи."""
        logger.info(self.tr("Получен сигнал о завершении записи от audio_capture"))
        self.model.is_recording = False

        try:
            if not self.audio_capture:
                logger.warning(
                    self.tr(
                        "audio_capture отсутствует при обработке завершения записи."
                    )
                )
                return
            audio_data = self.audio_capture.get_recorded_data()
            if audio_data and len(audio_data) > 0:
                logger.info(
                    self.tr("Аудиоданные успешно получены из буфера: {} байт.").format(
                        len(audio_data[0])
                        if isinstance(audio_data, tuple) and audio_data
                        else len(audio_data)
                    )
                )
                # Если выбран режим стриминга — не запускаем воркер распознавания
                is_streaming_mode = self._is_streaming_mode_selected()

                if is_streaming_mode:
                    logger.info(
                        self.tr("Режим Streaming: воркер распознавания не запускается.")
                    )
                    # Покажем поле текста для финальных результатов стрима
                    self.ui_state.ensure_text_visible(self.view, min_height=150)
                    QApplication.processEvents()
                else:
                    if self.model.auto_recognition_enabled:
                        logger.debug(
                            self.tr(
                                "Автоматическое распознавание включено, запускаем контроллер распознавания."
                            )
                        )
                        self.recognition_controller.recognize_audio_data(audio_data)
                    else:
                        logger.info(self.tr("Автоматическое распознавание выключено."))
                        self.ui_state.ensure_text_visible(self.view, min_height=150)
                        self.model.current_text = self.tr(
                            "Запись завершена. Отредактируйте текст или нажмите 'Готово'."
                        )
                        QApplication.processEvents()
            else:
                logger.warning(
                    self.tr(
                        "Не удалось получить аудиоданные из буфера (пустые данные или null)."
                    )
                )
                self.model.current_text = self.tr("<нет записи>")

        except Exception as e:
            logger.error(
                self.tr(
                    "Ошибка при обработке аудиоданных в _on_recording_stopped: {}"
                ).format(e),
                exc_info=True,
            )
            self.model.error_message = self.tr("Ошибка обработки аудио: {}").format(e)

    # Сглаживание уровня звука перенесено в SoundLevelController

    # Удалено: распознавание через локальные thread/worker вынесено в RecognitionController

    def _handle_successful_recognition(self, text: str):
        """Обработчик успешного распознавания: списание средств и т.д."""
        MonetizationAdapter.consume_on_success(
            self.monetization_service, self.audio_capture
        )

    # Удалено: обработка результата распознавания перенесена в RecognitionController

    # Удалено: обработка ошибок распознавания перенесена в RecognitionController

    def get_annotation_text(self) -> str:
        """
        Получение текста аннотации.

        Returns:
            Текст аннотации
        """
        return self.model.current_text

    def _set_annotation_text(self, text: str):
        """
        Установка текста аннотации.

        Args:
            text: Текст аннотации
        """
        self.model.current_text = text

    def showEvent(self, event: QShowEvent):
        super().showEvent(event)  # Вызов super() в начале
        # Не сбрасываем состояние если текст уже установлен извне (например, из адаптера)
        if not self.model.current_text:
            self.model.reset_state()

        self.view.text_edit.setPlaceholderText(self.tr("Говорите..."))

        if not self.model.is_recognizing:
            self.view.show_text_edit(False)
            # self.view.setMinimumHeight(40) # управляется из view.show_text_edit
            # self.view.resize(self.view.width(), 40) # управляется из view.show_text_edit
        else:
            self.view.show_text_edit(True)

        # Сбрасываем флаг отправки аннотации при каждом показе виджета,
        # чтобы можно было отправить новую аннотацию, если виджет был скрыт и показан снова.
        self.model.annotation_emitted_once = False
        self.setFocus()  # Устанавливаем фокус на виджет при показе
        QTimer.singleShot(0, self.adjustSize)  # Корректируем размер после отображения
        QTimer.singleShot(
            200, self._check_recognizer_status
        )  # Проверяем статус распознавателя с небольшой задержкой

    def _check_recognizer_status(self):
        """Проверяет наличие загруженного распознавателя и уведомляет пользователя, если он отсутствует."""
        # Если диалог уже был показан или настройки открываются - пропускаем
        if self._recognizer_warning_shown or self._opening_settings_in_progress:
            logger.debug(
                "_check_recognizer_status: диалог уже показан или настройки открываются, пропускаем"
            )
            return

        # Если выбран режим стриминга, проверка креденшелов выполняется отдельно
        if self._is_streaming_mode_selected():
            return

        # Если распознаватель загружен - всё в порядке
        if self.recognizer is not None:
            return

        if not getattr(self, "_recognizer_load_attempted", False):
            return

        # Устанавливаем флаг, чтобы не показывать диалог повторно
        self._recognizer_warning_shown = True
        logger.warning(
            "_check_recognizer_status: Распознаватель не загружен. Показываем диалог."
        )

        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Warning)
        msg_box.setWindowTitle(self.tr("Модель не найдена"))
        msg_box.setText(
            self.tr(
                "Не удалось инициализировать распознаватель речи. Возможно, модель не выбрана или не загружена или API ключ не указан."
            )
        )

        open_settings_btn = msg_box.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        msg_box.setDefaultButton(open_settings_btn)

        if self.windowFlags() & Qt.WindowStaysOnTopHint:
            msg_box.setWindowFlags(msg_box.windowFlags() | Qt.WindowStaysOnTopHint)

        msg_box.exec()

        # Открываем настройки с небольшой задержкой
        QTimer.singleShot(50, self.open_settings_dialog)

    def focusOutEvent(self, event: QFocusEvent):
        try:
            if hasattr(self, "focus_handler") and self.focus_handler:
                self.focus_handler.handle_focus_out(event)
            else:
                super().focusOutEvent(event)
        except Exception:
            super().focusOutEvent(event)

    def _on_settings_applied(self, recognizer_instance):
        """Синхронизирует виджет с применёнными настройками (включая режим стриминга)."""
        logger.info(self.tr("Настройки распознавания применены из диалога."))
        try:
            self._load_voice_settings()
            self.load_recognizer()
            try:
                target_ms = int(
                    self.settings_manager.get_setting(
                        "voice_recognition.streaming.target_chunk_ms", 400
                    )
                )
                self.streaming_controller.set_target_chunk_ms(target_ms)
            except Exception:
                pass
        except Exception:
            pass

    def set_voice_input_mode_enabled(self, enabled: bool):
        # Включает/выключает возможность голосового ввода (например, для блокировки во время рисования)
        pass

    def _finalize_annotation(self):
        logger.debug(self.tr("Завершение аннотации..."))
        if self.model.is_recording:
            logger.debug(
                self.tr(
                    "Запись активна. Устанавливаем флаг для завершения после распознавания."
                )
            )
            self.stop_recording(finalize_after=True)
        elif self.model.is_recognizing:
            logger.debug(
                self.tr("Распознавание активно. Устанавливаем флаг для завершения.")
            )
            self._finalize_after_recognition = True
        else:
            logger.debug(
                self.tr("Запись и распознавание неактивны. Немедленное завершение.")
            )
            self._emit_and_hide()

    def _emit_and_hide(self):
        if self.model.annotation_emitted_once:
            logger.debug(
                self.tr(
                    "Аннотация уже была отправлена один раз, повторная отправка отменена."
                )
            )
            VisibilityManager.hide_and_release(self)
            return

        text = self.model.current_text.strip()
        mode = self.settings_manager.get_setting("main.recognition_mode", 0)

        logger.info(
            self.tr("Аннотация готова: '{}...' ({} символов), режим: {}").format(
                text[:50], len(text), mode
            )
        )
        # Делегируем политику коммита специализированному помощнику
        handled, emit_text = CommitPolicy.apply(self, text, mode)
        if handled:
            return

        # Стандартный режим: отправляем текст и скрываем виджет
        if emit_text is not None and emit_text.strip():
            self.annotation_ready.emit(emit_text)
            self.model.annotation_emitted_once = True
        VisibilityManager.hide_and_release(self)
        VisibilityManager.return_focus(self)

        logger.debug(
            self.tr("VoiceAnnotationWidget reset, hidden, and keyboard released.")
        )

    def keyPressEvent(self, event):
        if not self.isVisible():  # Если виджет не видим, не обрабатываем нажатия
            super().keyPressEvent(event)  # Передаем событие дальше, если необходимо
            return

        if event.key() == Qt.Key.Key_Return or event.key() == Qt.Key.Key_Enter:
            logger.debug(self.tr("Нажата клавиша Enter/Return, завершаем аннотацию."))
            self._finalize_annotation()
        elif event.key() == Qt.Key.Key_Escape:
            logger.debug(
                self.tr(
                    "Нажата клавиша Escape, закрываем окно аналогично нажатию на крестик."
                )
            )
            self.close()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _on_close_clicked(self):
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        self.close()

    def closeEvent(self, event):
        logger.debug(self.tr("VoiceAnnotationWidget closeEvent"))
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        try:
            if (
                hasattr(self, "recognition_controller")
                and self.recognition_controller is not None
            ):
                self.recognition_controller.cancel_recognition()
        except Exception:
            pass
        # Принудительно останавливаем запись и потоки, если они активны
        try:
            if self._is_streaming_mode_selected() and hasattr(
                self, "streaming_controller"
            ):
                self.streaming_controller.stop_streaming()
        except Exception:
            pass
        if self.model.is_recording:
            self.stop_recording()

        super().closeEvent(event)


def run_voice_annotation_window():
    app = QApplication.instance()
    created = False
    if app is None:
        app = QApplication(sys.argv)
        created = True
    w = VoiceAnnotationWidget()
    w.open_as_window()
    if created:
        app.exec()
    return w


if __name__ == "__main__":
    run_voice_annotation_window()

import os as _os
import sys as _sys

_proj_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _proj_root not in _sys.path:
    _sys.path.insert(0, _proj_root)
