"""
Settings tab for Google Cloud Speech-to-Text.
"""

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
from typing import Any
from PySide6.QtCore import QCoreApplication, QEvent, QThread, Slot
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QLabel,
    QSizePolicy,
    QComboBox,
    QPushButton,
    QFileDialog,
    QHBoxLayout,
    QCheckBox,
    QSpinBox,
    QScrollArea,
    QToolButton,
)
from PySide6.QtCore import Qt
from voice_control.ui.settings_tabs.google_credential_check import (
    GoogleCredentialCheckWorker,
)
from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    retranslate_recording_limit_row,
)
from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
    GoogleRecognizerSettingsViewModel,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from utils.secret_types import SecretBackendError

# Import of the secrets system
try:
    from utils.secrets_config import secrets, save_secrets

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

# Import the base recognizer if it is needed for signals or shared logic
# from voice_control.recognizers.google_recognizer import GoogleSpeechRecognizer

logger = logging.getLogger(__name__)


class GoogleSettingsTab(QWidget):
    # If signals specific to this tab are needed, they can be defined here
    # settings_changed = Signal(dict) # Example
    _detached_credential_checks: set[tuple[QThread, GoogleCredentialCheckWorker]] = (
        set()
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._credential_check_thread: QThread | None = None
        self._credential_check_worker: GoogleCredentialCheckWorker | None = None
        self._credential_check_generation = 0
        self._credential_check_shutting_down = False
        self._init_ui()
        self.use_backend_checkbox.setVisible(False)
        self.label_user_token.setVisible(False)
        self.user_token_edit.setVisible(False)

    def retranslate_ui(self):
        self.google_settings_group.setTitle(
            self.tr("Настройки Google Cloud Speech-to-Text")
        )
        self.google_settings_group.setToolTip(
            self.tr("Настройки подключения к Google Cloud STT")
        )
        self.setup_hint_label.setText(
            self.tr(
                "Для распознавания нужен JSON-файл учётных данных сервисного аккаунта Google Cloud."
            )
        )
        self.label_credentials.setText(self.tr("Credentials JSON:"))
        self.google_credentials_edit.setPlaceholderText(
            self.tr("Укажите путь к JSON cred файла")
        )
        set_compact_icon(self.browse_credentials_button, self.tr("Выбрать файл учётных данных Google"), glyph='file-open')
        self.check_credentials_button.setText(self.tr("Проверить cred"))
        self.label_language.setText(self.tr("Язык:"))
        self.label_model.setText(self.tr("Модель:"))
        self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        self.label_mode.setText(self.tr("Режим:"))
        retranslate_recording_limit_row(self)
        self.google_mode_combo.setItemText(0, self.tr("Обычный (Batch)"))
        self.google_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.google_mode_combo.setItemText(2, self.tr("Обычный для файла (Legacy Async)"))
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
        self._update_guide_toggle_button_text()
        self._update_dynamic_visibility()

    def _init_ui(self):
        # Use self.layout if it is set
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
        # Remove the frame of the scroll area
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(12, 12, 12, 12)

        self.google_settings_group = QGroupBox()
        google_form_layout = QFormLayout(self.google_settings_group)
        google_form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        google_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        google_form_layout.setContentsMargins(8, 8, 8, 8)
        google_form_layout.setSpacing(8)

        self.setup_hint_label = QLabel()
        self.setup_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.setup_hint_label.setWordWrap(True)
        make_secondary(self.setup_hint_label)
        google_form_layout.addRow("", self.setup_hint_label)

        self.google_credentials_edit = QLineEdit()
        self.browse_credentials_button = QPushButton()
        self.check_credentials_button = QPushButton()
        cred_row = QHBoxLayout()
        cred_row.addWidget(self.google_credentials_edit)
        cred_row.addWidget(self.browse_credentials_button)
        cred_row.addWidget(self.check_credentials_button)
        self.credentials_row = cred_row
        self.label_credentials = QLabel()
        google_form_layout.addRow(self.label_credentials, cred_row)

        self.google_mode_combo = QComboBox()
        self.google_mode_combo.addItem("", "sdk")
        self.google_mode_combo.addItem("", "streaming")
        self.google_mode_combo.addItem("", "async")
        self.label_mode = QLabel()
        google_form_layout.addRow(self.label_mode, self.google_mode_combo)

        self.requirements_label = QLabel()
        self.requirements_label.setTextFormat(Qt.TextFormat.PlainText)
        self.requirements_label.setWordWrap(True)
        make_secondary(self.requirements_label)
        self.label_requirements = QLabel()
        google_form_layout.addRow(self.label_requirements, self.requirements_label)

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
        streaming_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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
        self.user_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_token_edit.setClearButtonEnabled(True)
        backend_row = QHBoxLayout()
        backend_row.addWidget(self.use_backend_checkbox)
        backend_row.addStretch()
        google_form_layout.addRow(backend_row)
        google_form_layout.addRow(self.label_user_token, self.user_token_edit)

        self.guide_toggle_button = QToolButton()
        self.guide_toggle_button.setCheckable(True)
        self.guide_toggle_button.setChecked(False)
        self.guide_toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.guide_toggle_button.setArrowType(Qt.ArrowType.RightArrow)
        google_form_layout.addRow("", self.guide_toggle_button)

        content_layout.addWidget(self.google_settings_group)
        content_layout.addWidget(self.streaming_group)
        self.guide_label = QLabel()
        self.guide_label.setWordWrap(True)
        self.guide_label.setOpenExternalLinks(True)
        make_secondary(self.guide_label)
        self.guide_label.setVisible(False)
        google_form_layout.addRow("", self.guide_label)
        content_layout.addStretch()  # Add a stretch element so that the group stays at the top

        # Finish the scroll area
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        layout.addWidget(scroll)

        self.retranslate_ui()
        self._apply_layout_standards()
        self._populate_google_options()
        self.browse_credentials_button.clicked.connect(self._browse_credentials)
        self.check_credentials_button.clicked.connect(self._check_credentials)
        self.use_backend_checkbox.toggled.connect(self._on_use_backend_toggled)
        self.google_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._update_requirements_text()
        self.guide_toggle_button.toggled.connect(self._toggle_guide)
        self._update_dynamic_visibility()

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
        self.google_model_combo.addItem(self.tr("Команды и поиск"), "command_and_search")
        self.google_model_combo.addItem(self.tr("Телефонный звонок"), "phone_call")
        self.google_model_combo.addItem(self.tr("Видео"), "video")
        self.google_model_combo.addItem(self.tr("Последняя короткая модель"), "latest_short")
        self.google_model_combo.addItem(self.tr("Последняя длинная модель"), "latest_long")
        self.google_sample_rate_combo.addItem("16000", "16000")
        self.google_sample_rate_combo.addItem("8000", "8000")
        self.google_sample_rate_combo.addItem("48000", "48000")

    def _browse_credentials(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите JSON credentials файл"),
            "",
            self.tr("Файлы JSON (*.json);;Все файлы (*)"),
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
        if hasattr(self, "guide_toggle_button"):
            self.guide_toggle_button.setSizePolicy(
                QSizePolicy.Fixed, QSizePolicy.Fixed
            )

    def _set_row_visible(self, label, field, visible: bool):
        if label:
            label.setVisible(visible)
        if hasattr(field, "itemAt"):
            for i in range(field.count()):
                item = field.itemAt(i)
                widget = item.widget()
                if widget:
                    widget.setVisible(visible)
        elif hasattr(field, "setVisible"):
            field.setVisible(visible)

    def _update_guide_toggle_button_text(self) -> None:
        self.guide_toggle_button.setText(
            self.tr("Скрыть гайд по cred и Google STT")
            if self.guide_toggle_button.isChecked()
            else self.tr("Показать гайд по cred и Google STT")
        )

    def _update_dynamic_visibility(self) -> None:
        use_backend = self.use_backend_checkbox.isChecked()
        mode = str(self.google_mode_combo.currentData() or "").strip()
        local_visible = not use_backend

        self._set_row_visible(
            self.label_credentials,
            self.credentials_row,
            local_visible,
        )
        self._set_row_visible(self.label_mode, self.google_mode_combo, local_visible)
        self._set_row_visible(
            self.label_language,
            self.google_language_combo,
            local_visible,
        )
        self._set_row_visible(self.label_model, self.google_model_combo, local_visible)
        self._set_row_visible(
            self.label_sample_rate,
            self.google_sample_rate_combo,
            local_visible,
        )
        self._set_row_visible(
            getattr(self, "label_recording_max_duration", None),
            getattr(self, "recording_max_duration_spin", None),
            local_visible,
        )
        self._set_row_visible(self.label_user_token, self.user_token_edit, use_backend)
        self.guide_toggle_button.setVisible(local_visible)
        self.guide_label.setVisible(
            local_visible and self.guide_toggle_button.isChecked()
        )
        self.streaming_group.setVisible(local_visible and mode == "streaming")

    def is_valid(self, *, show_message: bool = True) -> bool:
        if self.use_backend_checkbox.isChecked():
            return True
        mode = self.google_mode_combo.currentData()
        cred = self.google_credentials_edit.text().strip()
        if mode in ("sdk", "streaming", "async"):
            if not cred:
                if show_message:
                    notifications.warning(
                        self,
                        self.tr("Ошибка Google"),
                        self.tr("Укажите путь к JSON credentials."),
                    )
                return False
            return True
        return True

    def save_specific_settings(self, settings_manager: Any) -> None:
        self._current_view_model().persist(
            settings_manager,
            save_user_token=self._save_user_token if _SECRETS_AVAILABLE else None,
        )
        logger.info("Google settings saved.")

    def load_specific_settings(self, settings_manager: Any) -> None:
        self.setEnabled(True)
        try:
            view_model = GoogleRecognizerSettingsViewModel.load(
                settings_manager,
                load_user_token=self._load_user_token,
            )
        except SecretBackendError:
            logger.exception("Failed to read the Google backend secret")
            self.setEnabled(False)
            notifications.critical(
                self,
                self.tr("Хранилище секретов недоступно"),
                self.tr(
                    "Настройки Google заблокированы: не удалось прочитать "
                    "системное хранилище секретов. Подробности записаны в журнал."
                ),
            )
            return

        self.google_credentials_edit.setText(view_model.google_credentials_path)
        idx_lang = self.google_language_combo.findData(view_model.language)
        if idx_lang != -1:
            self.google_language_combo.setCurrentIndex(idx_lang)
        idx_model = self.google_model_combo.findData(view_model.model)
        if idx_model != -1:
            self.google_model_combo.setCurrentIndex(idx_model)
        idx_sr = self.google_sample_rate_combo.findData(str(view_model.sample_rate))
        if idx_sr != -1:
            self.google_sample_rate_combo.setCurrentIndex(idx_sr)
        idx_mode = self.google_mode_combo.findData(view_model.mode)
        if idx_mode != -1:
            self.google_mode_combo.setCurrentIndex(idx_mode)
        self.use_backend_checkbox.setChecked(False)
        if hasattr(self, "streaming_chunk_ms_spin"):
            self.streaming_chunk_ms_spin.setValue(view_model.target_chunk_ms)
        try:
            self.streaming_single_utterance_checkbox.setChecked(
                view_model.single_utterance
            )
        except Exception:
            pass
        try:
            if hasattr(self, "streaming_interim_checkbox"):
                self.streaming_interim_checkbox.setChecked(
                    view_model.interim_results
                )
        except Exception:
            pass
        self.recording_max_duration_spin.setValue(view_model.max_duration)
        self.user_token_edit.setText(view_model.user_token)

        self._on_use_backend_toggled(view_model.use_backend)
        self._on_mode_changed(self.google_mode_combo.currentIndex())
        logger.info("Google settings loaded.")

    def get_settings(self) -> dict:
        return self._current_view_model().to_runtime_settings_dict()

    def _current_view_model(self) -> GoogleRecognizerSettingsViewModel:
        return GoogleRecognizerSettingsViewModel(
            google_credentials_path=self.google_credentials_edit.text().strip(),
            language=str(self.google_language_combo.currentData() or "ru-RU"),
            model=str(self.google_model_combo.currentData() or "default"),
            sample_rate=int(self.google_sample_rate_combo.currentData() or 16000),
            mode=str(self.google_mode_combo.currentData() or "streaming"),
            use_backend=False,
            target_chunk_ms=(
                int(self.streaming_chunk_ms_spin.value())
                if hasattr(self, "streaming_chunk_ms_spin")
                else 400
            ),
            single_utterance=(
                bool(self.streaming_single_utterance_checkbox.isChecked())
                if hasattr(self, "streaming_single_utterance_checkbox")
                else False
            ),
            interim_results=(
                bool(self.streaming_interim_checkbox.isChecked())
                if hasattr(self, "streaming_interim_checkbox")
                else False
            ),
            user_token=self.user_token_edit.text().strip(),
            max_duration=self.recording_max_duration_spin.value(),
        )

    def _load_user_token(self) -> str:
        if not _SECRETS_AVAILABLE:
            raise SecretBackendError(
                "SCREPH_USER_TOKEN",
                "secrets_config is unavailable",
            )
        return str(secrets.get("SCREPH_USER_TOKEN", "") or "")

    def _save_user_token(self, value: str) -> None:
        token = str(value or "").strip()
        if not token:
            return
        if not secrets.set("SCREPH_USER_TOKEN", token):
            raise SecretBackendError("SCREPH_USER_TOKEN", "could not store secret")
        if not save_secrets():
            raise SecretBackendError(
                "SCREPH_USER_TOKEN", "could not save secrets to the secure backend"
            )
        logger.info("The user token has been saved to the encrypted storage")

    def _on_use_backend_toggled(self, checked: bool):
        self.google_language_combo.setEnabled(not checked)
        self.google_model_combo.setEnabled(not checked)
        self.google_sample_rate_combo.setEnabled(not checked)
        self.google_mode_combo.setEnabled(not checked)
        self.streaming_group.setEnabled(not checked)
        self._update_dynamic_visibility()
        self._update_requirements_text()

    def _on_mode_changed(self, index: int):
        mode = self.google_mode_combo.itemData(index)
        self.streaming_group.setVisible(
            mode == "streaming" and not self.use_backend_checkbox.isChecked()
        )
        self._update_dynamic_visibility()
        self._update_requirements_text()

    def _check_credentials(self):
        if self._credential_check_thread is not None:
            return
        cred = self.google_credentials_edit.text().strip()
        if not cred:
            notifications.warning(
                self,
                self.tr("Проверка cred"),
                self.tr("Укажите путь к JSON credentials."),
            )
            return

        self._credential_check_generation += 1
        worker = GoogleCredentialCheckWorker(
            self._credential_check_generation,
            cred,
            str(self.google_language_combo.currentData() or "ru-RU"),
        )
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.result.connect(self._handle_credential_check_result)
        worker.finished.connect(worker.deleteLater)
        # Quit from the worker thread itself. A queued quit could be lost if
        # the GUI event loop stops while the bounded RPC is still running.
        worker.finished.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(self._finalize_credential_check_thread)
        thread.finished.connect(thread.deleteLater)
        self._credential_check_worker = worker
        self._credential_check_thread = thread
        self.check_credentials_button.setEnabled(False)
        thread.start()

    @Slot(int, str, str)
    def _handle_credential_check_result(
        self, generation: int, outcome: str, _message: str
    ) -> None:
        if (
            self._credential_check_shutting_down
            or generation != self._credential_check_generation
        ):
            return
        title = self.tr("Проверка cred")
        if outcome == "success":
            notifications.information(
                self, title, self.tr("Креденшелы проверены (операция выполнена).")
            )
        elif outcome == "access":
            notifications.critical(
                self,
                title,
                self.tr("Google отклонил credentials или доступ к Speech-to-Text."),
            )
        elif outcome == "network":
            notifications.warning(
                self,
                title,
                self.tr("Не удалось выполнить сетевую проверку Google. Проверьте соединение и повторите."),
            )
        else:
            notifications.critical(
                self,
                title,
                self.tr("Не удалось проверить credentials Google. Проверьте JSON-файл и настройки проекта."),
            )

    @Slot()
    def _finalize_credential_check_thread(self) -> None:
        if self.sender() is not self._credential_check_thread:
            return
        self._credential_check_thread = None
        self._credential_check_worker = None
        if not self._credential_check_shutting_down:
            self.check_credentials_button.setEnabled(True)

    def _shutdown_credential_check(self) -> None:
        self._credential_check_shutting_down = True
        self._credential_check_generation += 1
        thread = self._credential_check_thread
        worker = self._credential_check_worker
        if worker is not None:
            worker.request_cancel()
        if thread is not None and worker is not None:
            detached = (thread, worker)
            self._detached_credential_checks.add(detached)
            thread.finished.connect(
                lambda: GoogleSettingsTab._detached_credential_checks.discard(detached)
            )
            self._credential_check_thread = None
            self._credential_check_worker = None

    def closeEvent(self, event) -> None:
        self._shutdown_credential_check()
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        self._credential_check_shutting_down = False
        if self._credential_check_thread is None:
            self.check_credentials_button.setEnabled(True)
        super().showEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.DeferredDelete:
            self._shutdown_credential_check()
        return super().event(event)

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
            # A simple hint without mandatory asterisks
            try:
                self.requirements_label.setText(text)
            except Exception:
                pass
        except Exception:
            pass

    def _toggle_guide(self, checked: bool):
        self.guide_toggle_button.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self._update_guide_toggle_button_text()
        self.guide_label.setVisible(
            bool(checked) and not self.use_backend_checkbox.isChecked()
        )


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys

    # Logging setup for the test
    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; max-width: 300px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }\n"
        "QComboBox QAbstractItemView { max-width: 300px; }"
    )
    window = GoogleSettingsTab()
    window.setWindowTitle(
        QCoreApplication.translate(
            "GoogleSettingsTab",
            "Тест вкладки настроек Google",
        )
    )
    window.show()
    sys.exit(app.exec())
