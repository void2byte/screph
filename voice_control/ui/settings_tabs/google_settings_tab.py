"""
Вкладка настроек для Google Cloud Speech-to-Text.
"""

import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QMessageBox,
    QLabel,
    QSizePolicy,
    QComboBox,
    QPushButton,
    QFileDialog,
    QHBoxLayout,
    QCheckBox,
    QSpinBox,
    QScrollArea,
)
from PySide6.QtCore import Qt, Signal
from settings_modules.settings_manager import SettingsManager
from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    load_recording_limit,
    retranslate_recording_limit_row,
    save_recording_limit,
)

# Импорт системы секретов
try:
    from secrets_config import secrets, save_secrets

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

# Импортируем базовый распознаватель, если он будет нужен для сигналов или общей логики
# from voice_control.recognizers.google_recognizer import GoogleSpeechRecognizer

logger = logging.getLogger(__name__)


class GoogleSettingsTab(QWidget):
    # Если нужны сигналы, специфичные для этой вкладки, их можно определить здесь
    # settings_changed = Signal(dict) # Пример

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()

    def retranslate_ui(self):
        self.google_settings_group.setTitle(
            self.tr("Настройки Google Cloud Speech-to-Text")
        )
        self.google_settings_group.setToolTip(
            self.tr("Настройки подключения к Google Cloud STT")
        )
        self.label_credentials.setText(self.tr("Credentials JSON:"))
        self.google_credentials_edit.setPlaceholderText(
            self.tr("Укажите путь к JSON cred файла")
        )
        self.browse_credentials_button.setText(self.tr("Обзор..."))
        self.check_credentials_button.setText(self.tr("Проверить cred"))
        self.label_language.setText(self.tr("Язык:"))
        self.label_model.setText(self.tr("Модель:"))
        self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        self.label_mode.setText(self.tr("Режим:"))
        retranslate_recording_limit_row(self)
        self.google_mode_combo.setItemText(0, self.tr("Синхронный (SDK)"))
        self.google_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.google_mode_combo.setItemText(2, self.tr("Асинхронный (Async)"))
        self.use_backend_checkbox.setText(
            self.tr("Использовать пакетные минуты (через бэкенд)")
        )
        self.label_user_token.setText(self.tr("Токен пользователя:"))
        self.streaming_group.setTitle(self.tr("Настройки стриминга"))
        self.label_chunk_ms.setText(self.tr("Тайминг чанка (мс):"))
        if hasattr(self, "label_requirements"):
            self.label_requirements.setText(self.tr("Требования:"))
        self.label_streaming_single_utterance.setText(
            self.tr("Один запрос (single_utterance):")
        )
        if hasattr(self, "label_streaming_interim"):
            self.label_streaming_interim.setText(
                self.tr("Промежуточные результаты (interim_results):")
            )
        if hasattr(self, "guide_toggle_button"):
            self.guide_toggle_button.setText(
                self.tr("Показать гайд по cred и Google STT")
            )
        self.guide_label.setText(
            self.tr(
                "Коротко:\n"
                "1) Включите Cloud Speech-to-Text API в проекте.\n"
                "2) Создайте сервисный аккаунт и ключ JSON (IAM → Service Accounts → Keys).\n"
                "3) Укажите путь к JSON и нажмите ‘Проверить cred’.\n\n"
                "Роль: Speech-to-Text User (минимально достаточная).\n"
                "Полный гайд: <a href='https://cloud.google.com/speech-to-text/docs/quickstart-client-libraries'>Quickstart</a>"
            )
        )

    def _init_ui(self):
        # Используем self.layout если установлен
        if not self.layout():
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout = self.layout()
            layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Убираем рамку у скролла
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(12, 12, 12, 12)

        self.google_settings_group = QGroupBox()
        google_form_layout = QFormLayout(self.google_settings_group)
        google_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.google_credentials_edit = QLineEdit()
        self.browse_credentials_button = QPushButton()
        self.check_credentials_button = QPushButton()
        cred_row = QHBoxLayout()
        cred_row.addWidget(self.google_credentials_edit)
        cred_row.addWidget(self.browse_credentials_button)
        cred_row.addWidget(self.check_credentials_button)
        self.label_credentials = QLabel()
        google_form_layout.addRow(self.label_credentials, cred_row)

        self.google_mode_combo = QComboBox()
        self.google_mode_combo.addItem("", "sdk")
        self.google_mode_combo.addItem("", "streaming")
        self.google_mode_combo.addItem("", "async")
        self.label_mode = QLabel()
        google_form_layout.addRow(self.label_mode, self.google_mode_combo)

        self.google_language_combo = QComboBox()
        self.label_language = QLabel()
        google_form_layout.addRow(self.label_language, self.google_language_combo)

        self.google_model_combo = QComboBox()
        self.label_model = QLabel()
        google_form_layout.addRow(self.label_model, self.google_model_combo)

        self.google_sample_rate_combo = QComboBox()
        self.label_sample_rate = QLabel()
        google_form_layout.addRow(self.label_sample_rate, self.google_sample_rate_combo)
        add_recording_limit_row(self, google_form_layout)

        self.streaming_group = QGroupBox()
        streaming_form = QFormLayout(self.streaming_group)
        streaming_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.streaming_chunk_ms_spin = QSpinBox()
        self.streaming_chunk_ms_spin.setRange(100, 1000)
        self.streaming_chunk_ms_spin.setSingleStep(50)
        self.streaming_chunk_ms_spin.setValue(400)
        self.label_chunk_ms = QLabel()
        streaming_form.addRow(self.label_chunk_ms, self.streaming_chunk_ms_spin)

        self.streaming_single_utterance_checkbox = QCheckBox()
        self.label_streaming_single_utterance = QLabel()
        streaming_form.addRow(
            self.label_streaming_single_utterance,
            self.streaming_single_utterance_checkbox,
        )

        self.use_backend_checkbox = QCheckBox()
        self.label_user_token = QLabel()
        self.user_token_edit = QLineEdit()
        backend_row = QHBoxLayout()
        backend_row.addWidget(self.use_backend_checkbox)
        backend_row.addStretch()
        google_form_layout.addRow(backend_row)
        google_form_layout.addRow(self.label_user_token, self.user_token_edit)

        content_layout.addWidget(self.google_settings_group)
        content_layout.addWidget(self.streaming_group)
        # Дополнительные компоненты: гайд по настройке и toggle
        self.guide_toggle_button = QPushButton()
        self.guide_label = QLabel()
        self.guide_label.setWordWrap(True)
        self.guide_label.setOpenExternalLinks(True)
        self.guide_label.setVisible(False)
        content_layout.addWidget(self.guide_toggle_button)
        content_layout.addWidget(self.guide_label)
        content_layout.addStretch()  # Добавляем растягивающийся элемент, чтобы группа была вверху

        # Завершаем scroll area
        scroll.setWidget(content)
        layout.addWidget(scroll)

        self.retranslate_ui()
        self._apply_layout_standards()
        self._populate_google_options()
        self.browse_credentials_button.clicked.connect(self._browse_credentials)
        self.check_credentials_button.clicked.connect(self._check_credentials)
        self.use_backend_checkbox.toggled.connect(self._on_use_backend_toggled)
        self.google_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._update_requirements_text()
        self.guide_toggle_button.clicked.connect(self._toggle_guide)

    def _populate_google_options(self):
        self.google_language_combo.addItem(self.tr("Русский"), "ru-RU")
        self.google_language_combo.addItem(self.tr("Английский (США)"), "en-US")
        self.google_language_combo.addItem(
            self.tr("Английский (Великобритания)"), "en-GB"
        )
        self.google_language_combo.addItem(self.tr("Испанский"), "es-ES")
        self.google_language_combo.addItem(self.tr("Французский"), "fr-FR")
        self.google_language_combo.addItem(self.tr("Немецкий"), "de-DE")
        self.google_model_combo.addItem(self.tr("По умолчанию"), "default")
        self.google_model_combo.addItem("Command and Search", "command_and_search")
        self.google_model_combo.addItem("Phone Call", "phone_call")
        self.google_model_combo.addItem("Video", "video")
        self.google_model_combo.addItem("Latest short", "latest_short")
        self.google_model_combo.addItem("Latest long", "latest_long")
        self.google_sample_rate_combo.addItem("16000", "16000")
        self.google_sample_rate_combo.addItem("8000", "8000")
        self.google_sample_rate_combo.addItem("48000", "48000")

    def _browse_credentials(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите JSON credentials файл"),
            "",
            "JSON Files (*.json);;All Files (*)",
        )
        if path:
            self.google_credentials_edit.setText(path)

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        form = self.google_settings_group.layout()
        if form:
            form.setContentsMargins(8, 8, 8, 8)
            form.setSpacing(8)
        self.google_credentials_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed
        )
        self.google_credentials_edit.setMinimumWidth(280)
        self.user_token_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.user_token_edit.setMinimumWidth(280)
        if hasattr(self, "streaming_single_utterance_checkbox"):
            self.streaming_single_utterance_checkbox.setSizePolicy(
                QSizePolicy.Fixed, QSizePolicy.Fixed
            )
        if hasattr(self, "streaming_interim_checkbox"):
            self.streaming_interim_checkbox.setSizePolicy(
                QSizePolicy.Fixed, QSizePolicy.Fixed
            )

    def is_valid(self) -> bool:
        if self.use_backend_checkbox.isChecked():
            return True
        mode = self.google_mode_combo.currentData()
        cred = self.google_credentials_edit.text().strip()
        if mode in ("sdk", "streaming", "async"):
            if not cred:
                QMessageBox.warning(
                    self,
                    self.tr("Ошибка Google"),
                    self.tr("Укажите путь к JSON credentials."),
                )
                return False
            return True
        return True

    def save_specific_settings(self, settings_manager: "SettingsManager") -> None:
        cred = self.google_credentials_edit.text().strip()
        lang = self.google_language_combo.currentData()
        model = self.google_model_combo.currentData()
        sr = int(self.google_sample_rate_combo.currentData())
        mode = self.google_mode_combo.currentData()
        use_backend = self.use_backend_checkbox.isChecked()
        user_token = self.user_token_edit.text().strip()

        # Сохраняем user_token в зашифрованное хранилище
        if _SECRETS_AVAILABLE and user_token:
            secrets.set("SCREPH_USER_TOKEN", user_token)
            save_secrets()
            logger.info("Токен пользователя сохранён в зашифрованное хранилище")

        settings_manager.update_settings(
            {
                "voice_recognition": {
                    "google": {
                        "google_credentials_path": cred,
                        "language": lang,
                        "model": model,
                        "sample_rate": sr,
                        "mode": mode,
                        "use_backend": use_backend,
                    },
                    "streaming": {
                        "target_chunk_ms": (
                            int(
                                getattr(
                                    self, "streaming_chunk_ms_spin", QSpinBox()
                                ).value()
                            )
                            if hasattr(self, "streaming_chunk_ms_spin")
                            else 400
                        ),
                        "single_utterance": (
                            bool(
                                getattr(
                                    self,
                                    "streaming_single_utterance_checkbox",
                                    QCheckBox(),
                                ).isChecked()
                            )
                            if hasattr(self, "streaming_single_utterance_checkbox")
                            else False
                        ),
                        "interim_results": (
                            bool(
                                getattr(
                                    self, "streaming_interim_checkbox", QCheckBox()
                                ).isChecked()
                            )
                            if hasattr(self, "streaming_interim_checkbox")
                            else False
                        ),
                    },
                    "backend": {
                        # user_token НЕ сохраняем в открытый конфиг
                    },
                }
            }
        )
        save_recording_limit(
            settings_manager,
            "google",
            self.recording_max_duration_spin.value(),
        )
        logger.info("Настройки Google сохранены.")

    def load_specific_settings(self, settings_manager: "SettingsManager") -> None:
        cred = settings_manager.get_setting(
            "voice_recognition.google.google_credentials_path", ""
        )
        lang = settings_manager.get_setting(
            "voice_recognition.google.language", "ru-RU"
        )
        model = settings_manager.get_setting(
            "voice_recognition.google.model", "default"
        )
        sr = str(
            settings_manager.get_setting("voice_recognition.google.sample_rate", 16000)
        )
        mode = settings_manager.get_setting(
            "voice_recognition.google.mode", "streaming"
        )
        use_backend = bool(
            settings_manager.get_setting("voice_recognition.google.use_backend", False)
        )
        self.google_credentials_edit.setText(cred)
        idx_lang = self.google_language_combo.findData(lang)
        if idx_lang != -1:
            self.google_language_combo.setCurrentIndex(idx_lang)
        idx_model = self.google_model_combo.findData(model)
        if idx_model != -1:
            self.google_model_combo.setCurrentIndex(idx_model)
        idx_sr = self.google_sample_rate_combo.findData(sr)
        if idx_sr != -1:
            self.google_sample_rate_combo.setCurrentIndex(idx_sr)
        idx_mode = self.google_mode_combo.findData(mode)
        if idx_mode != -1:
            self.google_mode_combo.setCurrentIndex(idx_mode)
        self.use_backend_checkbox.setChecked(use_backend)
        streaming_settings = settings_manager.get_setting(
            "voice_recognition.streaming", {}
        )
        if hasattr(self, "streaming_chunk_ms_spin"):
            self.streaming_chunk_ms_spin.setValue(
                int(streaming_settings.get("target_chunk_ms", 400))
            )
        try:
            self.streaming_single_utterance_checkbox.setChecked(
                bool(streaming_settings.get("single_utterance", False))
            )
        except Exception:
            pass
        try:
            if hasattr(self, "streaming_interim_checkbox"):
                self.streaming_interim_checkbox.setChecked(
                    bool(streaming_settings.get("interim_results", False))
                )
        except Exception:
            pass
        load_recording_limit(self, settings_manager, "google")

        # Загружаем user_token ТОЛЬКО из зашифрованного хранилища
        if _SECRETS_AVAILABLE:
            user_token = secrets.get("SCREPH_USER_TOKEN", "")
        else:
            user_token = ""
            logger.warning("secrets_config недоступен - user_token не загружен")
        self.user_token_edit.setText(user_token)

        self._on_use_backend_toggled(use_backend)
        self._on_mode_changed(self.google_mode_combo.currentIndex())
        logger.info("Настройки Google загружены.")

    def get_settings(self) -> dict:
        return {
            "google_credentials_path": self.google_credentials_edit.text().strip(),
            "language": self.google_language_combo.currentData(),
            "model": self.google_model_combo.currentData(),
            "sample_rate": int(self.google_sample_rate_combo.currentData()),
            "mode": self.google_mode_combo.currentData(),
            "use_backend": self.use_backend_checkbox.isChecked(),
        }

    def _on_use_backend_toggled(self, checked: bool):
        self.google_language_combo.setEnabled(not checked)
        self.google_model_combo.setEnabled(not checked)
        self.google_sample_rate_combo.setEnabled(not checked)
        self.google_mode_combo.setEnabled(not checked)
        self.streaming_group.setEnabled(not checked)

    def _on_mode_changed(self, index: int):
        mode = self.google_mode_combo.itemData(index)
        self.streaming_group.setVisible(mode == "streaming")
        self._update_requirements_text()

    def _check_credentials(self):
        try:
            cred = self.google_credentials_edit.text().strip()
            if not cred:
                QMessageBox.warning(
                    self,
                    self.tr("Проверка cred"),
                    self.tr("Укажите путь к JSON credentials."),
                )
                return
            import os

            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = cred
            from google.cloud import speech

            client = speech.SpeechClient()
            cfg = speech.RecognitionConfig(
                encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
                sample_rate_hertz=16000,
                language_code=self.google_language_combo.currentData(),
            )
            audio = speech.RecognitionAudio(content=b"\x00" * 3200)
            try:
                client.recognize(config=cfg, audio=audio)
                QMessageBox.information(
                    self,
                    self.tr("Проверка cred"),
                    self.tr("Креденшелы проверены (операция выполнена)."),
                )
            except Exception as e:
                msg = str(e)
                if "UNAUTHENTICATED" in msg or "permission" in msg.lower():
                    QMessageBox.critical(
                        self,
                        self.tr("Проверка cred"),
                        self.tr("Ошибка аутентификации: {}").format(msg),
                    )
                else:
                    QMessageBox.information(
                        self,
                        self.tr("Проверка cred"),
                        self.tr(
                            "Креденшелы приняты, но данные аудио некорректны: {}"
                        ).format(msg),
                    )
        except Exception as e:
            QMessageBox.critical(
                self,
                self.tr("Проверка cred"),
                self.tr("Ошибка инициализации: {}").format(e),
            )

    def _update_requirements_text(self):
        try:
            mode = self.google_mode_combo.currentData()
            use_backend = self.use_backend_checkbox.isChecked()
            if use_backend:
                text = self.tr("Режим бэкенда: локальные креденшелы не требуются.")
            elif mode == "sdk":
                text = self.tr("Режим SDK: обязателен JSON credentials.")
            elif mode == "streaming":
                text = self.tr("Режим Streaming: обязателен JSON credentials.")
            elif mode == "async":
                text = self.tr(
                    "Режим Async: обязателен JSON credentials (или gs:// URI для файлов)."
                )
            else:
                text = self.tr("Неизвестный режим: укажите JSON credentials.")
            # Простая подсказка без обязательных звездочек
            try:
                # Создаем при первом вызове, если не существует
                if not hasattr(self, "requirements_label"):
                    self.requirements_label = QLabel()
                    self.label_requirements = QLabel(self.tr("Требования:"))
                    self.google_settings_group.layout().addRow(
                        self.label_requirements, self.requirements_label
                    )
                self.requirements_label.setText(text)
            except Exception:
                pass
        except Exception:
            pass

    def _toggle_guide(self):
        try:
            self.guide_label.setVisible(not self.guide_label.isVisible())
        except Exception:
            pass


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys

    # Настройка логирования для теста
    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
    )
    window = GoogleSettingsTab()
    window.setWindowTitle(window.tr("Тест вкладки настроек Google"))
    window.show()
    sys.exit(app.exec())
