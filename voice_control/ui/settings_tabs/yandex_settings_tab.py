"""
Вкладка настроек для Yandex SpeechKit.
"""

import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QPushButton,
    QMessageBox,
    QLabel,
    QHBoxLayout,
    QCheckBox,
    QRadioButton,
    QButtonGroup,
    QSpinBox,
    QSizePolicy,
    QScrollArea,
)
from PySide6.QtCore import Signal, QThread, QObject, Qt, QEvent
from PySide6.QtGui import QMovie, QPixmap

from gui.api_key_helper import attach_provider_key_assistant
from settings_modules.tabs.base_settings_tab import apply_spinbox_max_width
from settings_modules.settings_manager import SettingsManager
from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    load_recording_limit,
    retranslate_recording_limit_row,
    save_recording_limit,
)

# Импорт системы шифрования секретов
try:
    from secrets_config import secrets, save_secrets

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

logger = logging.getLogger(__name__)


class YandexSettingsTab(QWidget):
    use_backend_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()
        self._populate_yandex_options()
        # Подключаем обработчики изменения режима и полей аутентификации
        try:
            self.yandex_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
            self.yandex_iam_token_edit.textChanged.connect(self._on_iam_text_changed)
            self.auth_method_group.buttonToggled.connect(self._on_auth_method_changed)
        except Exception:
            pass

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

        self.auth_group = QGroupBox()
        auth_layout = QFormLayout(self.auth_group)
        auth_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.yandex_mode_combo = QComboBox()
        self.label_mode = QLabel()
        auth_layout.addRow(self.label_mode, self.yandex_mode_combo)

        self.auth_api_radio = QRadioButton()
        self.auth_iam_radio = QRadioButton()
        self.auth_method_group = QButtonGroup(self)
        self.auth_method_group.addButton(self.auth_api_radio)
        self.auth_method_group.addButton(self.auth_iam_radio)
        auth_method_layout = QHBoxLayout()
        auth_method_layout.addWidget(self.auth_api_radio)
        auth_method_layout.addWidget(self.auth_iam_radio)
        self.label_auth_method = QLabel()
        auth_layout.addRow(self.label_auth_method, auth_method_layout)
        self.auth_method_row = auth_method_layout

        self.yandex_api_key_edit = QLineEdit()
        self.yandex_api_key_edit.setEchoMode(QLineEdit.Password)
        api_key_layout = QHBoxLayout()
        api_key_layout.addWidget(self.yandex_api_key_edit)
        self.check_yandex_key_button = QPushButton()
        self.check_yandex_key_button.clicked.connect(self.check_yandex_api_key)
        api_key_layout.addWidget(self.check_yandex_key_button)
        self.required_marker_api = QLabel("")
        self.required_marker_api.setStyleSheet("color:#d9534f;font-weight:bold;")
        attach_provider_key_assistant(
            api_key_layout,
            "yandex_api_key",
            self,
            before_widget=self.required_marker_api,
        )
        api_key_layout.addWidget(self.required_marker_api)
        self.label_api_key = QLabel()
        auth_layout.addRow(self.label_api_key, api_key_layout)
        self.api_key_row = api_key_layout

        self.key_status_label = QLabel()
        self.label_key_status = QLabel()
        auth_layout.addRow(self.label_key_status, self.key_status_label)

        self.yandex_iam_token_edit = QLineEdit()
        self.yandex_iam_token_edit.setEchoMode(QLineEdit.Password)
        iam_layout = QHBoxLayout()
        iam_layout.addWidget(self.yandex_iam_token_edit)
        self.required_marker_iam = QLabel("")
        self.required_marker_iam.setStyleSheet("color:#d9534f;font-weight:bold;")
        attach_provider_key_assistant(
            iam_layout,
            "yandex_iam_token",
            self,
            before_widget=self.required_marker_iam,
        )
        iam_layout.addWidget(self.required_marker_iam)
        self.label_iam_token = QLabel()
        auth_layout.addRow(self.label_iam_token, iam_layout)
        self.iam_row = iam_layout

        self.yandex_folder_id_edit = QLineEdit()
        folder_layout = QHBoxLayout()
        folder_layout.addWidget(self.yandex_folder_id_edit)
        self.required_marker_folder = QLabel("")
        self.required_marker_folder.setStyleSheet("color:#d9534f;font-weight:bold;")
        folder_layout.addWidget(self.required_marker_folder)
        self.label_folder_id = QLabel()
        auth_layout.addRow(self.label_folder_id, folder_layout)
        self.folder_row = folder_layout

        self.iam_status_label = QLabel()
        self.label_iam_status = QLabel()
        auth_layout.addRow(self.label_iam_status, self.iam_status_label)

        self.check_iam_button = QPushButton()
        self.check_iam_button.clicked.connect(self.check_yandex_iam_and_folder)
        auth_layout.addRow(QLabel(), self.check_iam_button)

        self.use_backend_checkbox = QCheckBox()
        self.use_backend_checkbox.toggled.connect(self._on_use_backend_toggled)
        auth_layout.addRow(self.use_backend_checkbox)

        self.user_token_edit = QLineEdit()
        self.label_user_token = QLabel()
        auth_layout.addRow(self.label_user_token, self.user_token_edit)

        self.requirements_label = QLabel()
        self.requirements_label.setWordWrap(True)
        self.label_requirements = QLabel()
        auth_layout.addRow(self.label_requirements, self.requirements_label)

        self.yandex_guide_toggle_button = QPushButton()
        auth_layout.addRow(self.yandex_guide_toggle_button)
        self.yandex_guide_label = QLabel()
        self.yandex_guide_label.setWordWrap(True)
        try:
            self.yandex_guide_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
            self.yandex_guide_label.setOpenExternalLinks(True)
        except Exception:
            pass
        self.yandex_guide_label.setVisible(False)
        auth_layout.addRow(QLabel(), self.yandex_guide_label)

        content_layout.addWidget(self.auth_group)

        self.general_group = QGroupBox()
        general_layout = QFormLayout(self.general_group)
        general_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.yandex_language_combo = QComboBox()
        self.label_language = QLabel()
        general_layout.addRow(self.label_language, self.yandex_language_combo)

        self.yandex_model_combo = QComboBox()
        self.label_model = QLabel()
        general_layout.addRow(self.label_model, self.yandex_model_combo)

        self.yandex_audio_format_combo = QComboBox()
        self.label_audio_format = QLabel()
        general_layout.addRow(self.label_audio_format, self.yandex_audio_format_combo)

        self.yandex_sample_rate_combo = QComboBox()
        self.label_sample_rate = QLabel()
        general_layout.addRow(self.label_sample_rate, self.yandex_sample_rate_combo)
        add_recording_limit_row(self, general_layout)

        content_layout.addWidget(self.general_group)

        self.streaming_group = QGroupBox()
        streaming_layout = QFormLayout(self.streaming_group)
        streaming_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.streaming_chunk_ms_spin = QSpinBox()
        self.streaming_chunk_ms_spin.setRange(100, 1000)
        self.streaming_chunk_ms_spin.setSingleStep(50)
        self.streaming_chunk_ms_spin.setValue(400)
        self.label_chunk_ms = QLabel()
        streaming_layout.addRow(self.label_chunk_ms, self.streaming_chunk_ms_spin)

        self.streaming_limit_enabled_checkbox = QCheckBox()
        self.streaming_limit_enabled_checkbox.setChecked(True)
        self.streaming_limit_enabled_checkbox.toggled.connect(
            lambda checked: self.streaming_max_session_sec_spin.setEnabled(checked)
        )
        self.label_limit_enabled = QLabel()
        streaming_layout.addRow(
            self.label_limit_enabled, self.streaming_limit_enabled_checkbox
        )

        self.streaming_max_session_sec_spin = QSpinBox()
        self.streaming_max_session_sec_spin.setRange(60, 3600)
        self.streaming_max_session_sec_spin.setSingleStep(30)
        self.streaming_max_session_sec_spin.setValue(300)
        self.label_max_session = QLabel()
        streaming_layout.addRow(
            self.label_max_session, self.streaming_max_session_sec_spin
        )

        self.streaming_auto_reload_checkbox = QCheckBox()
        self.streaming_auto_reload_checkbox.setChecked(True)
        self.label_auto_reload = QLabel()
        streaming_layout.addRow(
            self.label_auto_reload, self.streaming_auto_reload_checkbox
        )

        self.streaming_soft_session_sec_spin = QSpinBox()
        self.streaming_soft_session_sec_spin.setRange(60, 3600)
        self.streaming_soft_session_sec_spin.setSingleStep(10)
        self.streaming_soft_session_sec_spin.setValue(290)
        self.label_soft_session = QLabel()
        streaming_layout.addRow(
            self.label_soft_session, self.streaming_soft_session_sec_spin
        )

        content_layout.addWidget(self.streaming_group)
        content_layout.addStretch()

        # Завершаем scroll area
        scroll.setWidget(content)
        layout.addWidget(scroll)

        self.retranslate_ui()
        self._init_tooltips()
        self._apply_layout_standards()
        apply_spinbox_max_width(self, 120)
        try:
            self.yandex_guide_toggle_button.clicked.connect(self._toggle_yandex_guide)
        except Exception:
            pass

        # Init state
        if not self.auth_api_radio.isChecked() and not self.auth_iam_radio.isChecked():
            self.auth_api_radio.setChecked(True)

        self._update_requirements_text()
        self._update_required_markers()
        self._update_group_visibility()

    def _populate_yandex_options(self):
        self.yandex_mode_combo.addItem(self.tr("Синхронный (SDK)"), "sdk")
        self.yandex_mode_combo.addItem(self.tr("Потоковый (Streaming)"), "streaming")
        self.yandex_mode_combo.addItem(self.tr("Асинхронный (Async)"), "async")

        self.yandex_language_combo.addItem(self.tr("Русский"), "ru-RU")
        self.yandex_language_combo.addItem(self.tr("Английский"), "en-US")
        self.yandex_language_combo.addItem(self.tr("Турецкий"), "tr-TR")

        self.yandex_model_combo.addItem(self.tr("По умолчанию (general)"), "general")
        self.yandex_model_combo.addItem(
            self.tr("Распознавание коротких фраз (general:rc)"), "general:rc"
        )

        self.yandex_audio_format_combo.addItem("LPCM", "lpcm")
        self.yandex_audio_format_combo.addItem("OggOpus", "oggopus")

        self.yandex_sample_rate_combo.addItem(
            self.tr("Авто (рекомендуется для OggOpus)"), "0"
        )
        self.yandex_sample_rate_combo.addItem("8000", "8000")
        self.yandex_sample_rate_combo.addItem("16000", "16000")
        self.yandex_sample_rate_combo.addItem("48000", "48000")

    def retranslate_ui(self):
        self.auth_group.setTitle(self.tr("Аутентификация"))
        self.general_group.setTitle(self.tr("Параметры распознавания"))
        self.streaming_group.setTitle(self.tr("Настройки стриминга"))

        self.label_mode.setText(self.tr("Режим:"))
        self.label_auth_method.setText(self.tr("Способ аутентификации:"))
        self.auth_api_radio.setText(self.tr("API‑ключ"))
        self.auth_iam_radio.setText(self.tr("IAM‑токен"))
        self.label_api_key.setText(self.tr("API-ключ:"))
        self.yandex_api_key_edit.setPlaceholderText(self.tr("Введите API-ключ Yandex"))
        self.check_yandex_key_button.setText(self.tr("Проверить ключ"))
        self.label_key_status.setText(self.tr("Статус ключа:"))
        self.key_status_label.setText(self.tr("Не проверен"))
        self.label_iam_token.setText(self.tr("IAM-токен:"))
        self.yandex_iam_token_edit.setPlaceholderText(self.tr("Введите IAM-токен"))
        self.label_folder_id.setText(self.tr("Folder ID:"))
        self.yandex_folder_id_edit.setPlaceholderText(self.tr("Введите Folder ID"))
        self.label_iam_status.setText(self.tr("Статус IAM/Folder:"))
        self.iam_status_label.setText(self.tr("Не проверены"))
        self.check_iam_button.setText(self.tr("Проверить IAM/Folder"))
        self.use_backend_checkbox.setText(
            self.tr("Использовать пакетные минуты (через бэкенд)")
        )
        self.label_user_token.setText(self.tr("Токен пользователя:"))
        self.label_requirements.setText(self.tr("Требования:"))
        if hasattr(self, "yandex_guide_toggle_button"):
            self.yandex_guide_toggle_button.setText(
                self.tr("Показать гайд по API ключу/IAM")
            )
        if hasattr(self, "yandex_guide_label"):
            self.yandex_guide_label.setText(
                self.tr(
                    "Коротко:\n"
                    "1) Включите SpeechKit в облаке Yandex для вашего каталога.\n"
                    "2) Получите API‑ключ или IAM‑токен и Folder ID.\n"
                    "3) Заполните поля вверху и проверьте валидность.\n\n"
                    "Документация: <a href='https://cloud.yandex.ru/docs/speechkit'>cloud.yandex.ru/docs/speechkit</a>"
                )
            )

        self.label_language.setText(self.tr("Язык:"))
        self.label_model.setText(self.tr("Модель:"))
        self.label_audio_format.setText(self.tr("Формат аудио:"))
        self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        retranslate_recording_limit_row(self)

        self.label_chunk_ms.setText(self.tr("Тайминг чанка (мс):"))
        self.label_limit_enabled.setText(self.tr("Ограничивать длительность сессии"))
        self.streaming_limit_enabled_checkbox.setText(self.tr("Включено"))
        self.label_max_session.setText(self.tr("Макс. длительность (сек):"))
        self.label_auto_reload.setText(self.tr("Авто-перезапуск сессии"))
        self.streaming_auto_reload_checkbox.setText(self.tr("Включено"))
        self.label_soft_session.setText(self.tr("Мягкий перезапуск (сек):"))

        # Update combo texts
        self.yandex_mode_combo.setItemText(0, self.tr("Синхронный (SDK)"))
        self.yandex_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.yandex_mode_combo.setItemText(2, self.tr("Асинхронный (Async)"))

        self.yandex_language_combo.setItemText(0, self.tr("Русский"))
        self.yandex_language_combo.setItemText(1, self.tr("Английский"))
        self.yandex_language_combo.setItemText(2, self.tr("Турецкий"))

        self.yandex_model_combo.setItemText(0, self.tr("По умолчанию (general)"))
        self.yandex_model_combo.setItemText(
            1, self.tr("Распознавание коротких фраз (general:rc)")
        )

        self.yandex_sample_rate_combo.setItemText(
            0, self.tr("Авто (рекомендуется для OggOpus)")
        )

    def _init_tooltips(self):
        self.auth_group.setToolTip(self.tr("Настройки авторизации и выбора ключей"))
        self.general_group.setToolTip(self.tr("Общие параметры распознавания"))
        self.streaming_group.setToolTip(self.tr("Параметры потокового распознавания"))
        self.yandex_mode_combo.setToolTip(
            self.tr("Выберите режим работы распознавания")
        )
        self.auth_api_radio.setToolTip(
            self.tr("Использовать API‑ключ для аутентификации")
        )
        self.auth_iam_radio.setToolTip(self.tr("Использовать IAM‑токен (для Async)"))
        self.yandex_api_key_edit.setToolTip(
            self.tr("Введите API‑ключ Yandex SpeechKit")
        )
        self.check_yandex_key_button.setToolTip(
            self.tr("Проверить валидность API‑ключа")
        )
        self.key_status_label.setToolTip(self.tr("Статус проверки API‑ключа"))
        self.yandex_iam_token_edit.setToolTip(self.tr("Введите IAM‑токен Yandex Cloud"))
        self.yandex_folder_id_edit.setToolTip(
            self.tr("Введите Folder ID для проекта в Yandex Cloud")
        )
        self.check_iam_button.setToolTip(self.tr("Проверить IAM‑токен и Folder ID"))
        self.use_backend_checkbox.setToolTip(
            self.tr("Использовать пакетные минуты через бэкенд")
        )
        self.user_token_edit.setToolTip(
            self.tr("Токен пользователя для доступа к бэкенду")
        )
        self.requirements_label.setToolTip(
            self.tr("Подсказка по обязательным параметрам для выбранного режима")
        )
        self.yandex_language_combo.setToolTip(self.tr("Выберите язык распознавания"))
        self.yandex_model_combo.setToolTip(self.tr("Выберите модель распознавания"))
        self.yandex_audio_format_combo.setToolTip(self.tr("Выберите формат аудио"))
        self.yandex_sample_rate_combo.setToolTip(
            self.tr("Выберите частоту дискретизации аудио")
        )
        self.streaming_chunk_ms_spin.setToolTip(
            self.tr("Длительность одного аудиочанка для стрима (мс)")
        )
        self.streaming_limit_enabled_checkbox.setToolTip(
            self.tr("Включить ограничение длительности стрим‑сессии")
        )
        self.streaming_max_session_sec_spin.setToolTip(
            self.tr("Максимальная длительность одной стрим‑сессии (сек)")
        )
        self.streaming_auto_reload_checkbox.setToolTip(
            self.tr("Автоматически перезапускать стрим‑сессию")
        )
        self.streaming_soft_session_sec_spin.setToolTip(
            self.tr("Время мягкого перезапуска стрима (сек)")
        )

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.auth_group, self.general_group, self.streaming_group):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        line_edits_expand = [
            self.yandex_api_key_edit,
            getattr(self, "yandex_iam_token_edit", None),
            getattr(self, "yandex_folder_id_edit", None),
            self.user_token_edit,
        ]
        for w in line_edits_expand:
            if w:
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                w.setMinimumWidth(280)
        combos_compact = [
            self.yandex_mode_combo,
            self.yandex_language_combo,
            self.yandex_model_combo,
            self.yandex_audio_format_combo,
            self.yandex_sample_rate_combo,
        ]
        for c in combos_compact:
            c.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            c.setMinimumContentsLength(1)
        widgets_fixed = [
            self.check_yandex_key_button,
            getattr(self, "check_iam_button", None),
        ]
        for w in widgets_fixed:
            if w:
                w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        try:
            if hasattr(self, "yandex_guide_label"):
                self.yandex_guide_label.setSizePolicy(
                    QSizePolicy.Expanding, QSizePolicy.Fixed
                )
        except Exception:
            pass

    def _apply_mode_requirements(self, mode):
        is_streaming = mode == "streaming"
        self.streaming_group.setVisible(is_streaming)
        self._update_group_visibility()

    def _on_use_backend_toggled(self, checked: bool, _save=True):
        self.general_group.setEnabled(not checked)
        self.streaming_group.setEnabled(not checked)
        if _save:
            self.use_backend_changed.emit(checked)
        self._update_group_visibility()
        self._update_requirements_text()
        self._update_required_markers()

    def _set_row_visible(self, label, field, visible: bool):
        if label:
            label.setVisible(visible)
        if hasattr(field, "count"):
            for i in range(field.count()):
                item = field.itemAt(i)
                w = item.widget()
                if w:
                    w.setVisible(visible)
        elif hasattr(field, "setVisible"):
            field.setVisible(visible)

    def _update_group_visibility(self):
        mode = self.yandex_mode_combo.currentData()
        use_backend = self.use_backend_checkbox.isChecked()
        auth_iam = self.auth_iam_radio.isChecked()
        self._set_row_visible(
            self.label_auth_method, self.auth_method_row, not use_backend
        )
        self._set_row_visible(
            self.label_api_key,
            self.api_key_row,
            (not use_backend)
            and (mode in ("sdk", "streaming") or (mode == "async" and not auth_iam)),
        )
        self._set_row_visible(
            self.label_iam_token,
            self.iam_row,
            (not use_backend) and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            self.label_folder_id,
            self.folder_row,
            (not use_backend) and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            self.label_key_status,
            self.key_status_label,
            (not use_backend)
            and (mode in ("sdk", "streaming") or (mode == "async" and not auth_iam)),
        )
        self._set_row_visible(
            None,
            self.check_yandex_key_button,
            (not use_backend)
            and (mode in ("sdk", "streaming") or (mode == "async" and not auth_iam)),
        )
        self._set_row_visible(
            self.label_iam_status,
            self.iam_status_label,
            (not use_backend) and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            None,
            self.check_iam_button,
            (not use_backend) and (mode == "async" and auth_iam),
        )
        self._set_row_visible(self.label_user_token, self.user_token_edit, use_backend)

    def get_settings(self) -> dict:
        api_key = self.yandex_api_key_edit.text().strip()
        if not api_key:
            logger.warning("API-ключ Yandex не введен.")

        config = {
            "mode": self.yandex_mode_combo.currentData(),
            "api_key": api_key,
            "iam_token": (
                getattr(self, "yandex_iam_token_edit", QLineEdit()).text().strip()
                if hasattr(self, "yandex_iam_token_edit")
                else ""
            ),
            "folder_id": (
                getattr(self, "yandex_folder_id_edit", QLineEdit()).text().strip()
                if hasattr(self, "yandex_folder_id_edit")
                else ""
            ),
            "language_code": self.yandex_language_combo.currentData(),
            "model": self.yandex_model_combo.currentData(),
            "audio_format": self.yandex_audio_format_combo.currentData(),
            "sample_rate_hertz": (
                int(self.yandex_sample_rate_combo.currentData())
                if self.yandex_sample_rate_combo.currentData() != "0"
                else None
            ),
        }
        config = {k: v for k, v in config.items() if v is not None}
        return config

    def set_settings(self, config: dict):
        self.yandex_api_key_edit.setText(config.get("api_key", ""))
        mode = config.get("mode", "sdk")
        index = self.yandex_mode_combo.findData(mode)
        if index != -1:
            self.yandex_mode_combo.setCurrentIndex(index)
        if hasattr(self, "yandex_iam_token_edit"):
            self.yandex_iam_token_edit.setText(config.get("iam_token", ""))
        if hasattr(self, "yandex_folder_id_edit"):
            self.yandex_folder_id_edit.setText(config.get("folder_id", ""))

        lang_code = config.get("language_code", "ru-RU")
        index = self.yandex_language_combo.findData(lang_code)
        if index != -1:
            self.yandex_language_combo.setCurrentIndex(index)

        model = config.get("model", "general")
        index = self.yandex_model_combo.findData(model)
        if index != -1:
            self.yandex_model_combo.setCurrentIndex(index)

        audio_format = config.get("audio_format", "lpcm")
        index = self.yandex_audio_format_combo.findData(audio_format)
        if index != -1:
            self.yandex_audio_format_combo.setCurrentIndex(index)

        sample_rate = str(config.get("sample_rate_hertz", "0"))  # 0 для авто
        index = self.yandex_sample_rate_combo.findData(sample_rate)
        if index != -1:
            self.yandex_sample_rate_combo.setCurrentIndex(index)

        logger.debug(f"Настройки Yandex загружены: {config}")

    def is_valid(self) -> bool:
        if self.use_backend_checkbox.isChecked():
            return True

        mode = self.yandex_mode_combo.currentData()
        api_key = self.yandex_api_key_edit.text().strip()
        iam_token = (
            self.yandex_iam_token_edit.text().strip()
            if hasattr(self, "yandex_iam_token_edit")
            else ""
        )
        folder_id = (
            self.yandex_folder_id_edit.text().strip()
            if hasattr(self, "yandex_folder_id_edit")
            else ""
        )
        auth_iam = self.auth_iam_radio.isChecked()

        if mode in ("sdk", "streaming"):
            if not api_key:
                QMessageBox.warning(
                    self,
                    self.tr("Ошибка Yandex"),
                    self.tr(
                        "Для выбранного режима требуется API‑ключ. Введите API‑ключ или используйте пакетные минуты."
                    ),
                )
                return False
            return True

        if mode == "async":
            if auth_iam:
                if not iam_token:
                    QMessageBox.warning(
                        self,
                        self.tr("Ошибка Yandex"),
                        self.tr(
                            "Для режима Async при выборе IAM‑аутентификации обязателен IAM‑токен."
                        ),
                    )
                    return False
                if not folder_id:
                    QMessageBox.warning(
                        self,
                        self.tr("Ошибка Yandex"),
                        self.tr(
                            "Для режима Async при IAM‑аутентификации обязателен Folder ID."
                        ),
                    )
                    return False
                return True
            else:
                if not api_key:
                    QMessageBox.warning(
                        self,
                        self.tr("Ошибка Yandex"),
                        self.tr(
                            "Для режима Async при выборе API‑ключа обязателен API‑ключ."
                        ),
                    )
                    return False
                return True

        if not api_key:
            QMessageBox.warning(
                self,
                self.tr("Ошибка Yandex"),
                self.tr("Введите API‑ключ для Yandex SpeechKit."),
            )
            return False
        return True

    def load_specific_settings(self, settings_manager: SettingsManager) -> None:
        """Загружает специфичные для Yandex настройки.

        Секретные данные загружаются из зашифрованного хранилища secrets_config.
        """
        self.settings_manager = settings_manager
        yandex_settings = self.settings_manager.get_setting(
            "voice_recognition.yandex", {}
        )

        # Режим
        mode = yandex_settings.get("mode", "streaming")
        index = self.yandex_mode_combo.findData(mode)
        if index != -1:
            self.yandex_mode_combo.setCurrentIndex(index)

        # Загружаем секреты ТОЛЬКО из зашифрованного хранилища
        if _SECRETS_AVAILABLE:
            api_key = secrets.get("YANDEX_API_KEY", "")
            iam_token = secrets.get("YANDEX_IAM_TOKEN", "")
            folder_id = secrets.get("YANDEX_FOLDER_ID", "")
            user_token = secrets.get("SCREPH_USER_TOKEN", "")
        else:
            # secrets_config недоступен - поля останутся пустыми
            api_key = ""
            iam_token = ""
            folder_id = ""
            user_token = ""
            logger.warning("secrets_config недоступен - секреты не загружены")

        self.yandex_api_key_edit.setText(api_key)
        if hasattr(self, "yandex_iam_token_edit"):
            self.yandex_iam_token_edit.setText(iam_token)
        if hasattr(self, "yandex_folder_id_edit"):
            self.yandex_folder_id_edit.setText(folder_id)

        lang_code = yandex_settings.get("language_code", "ru-RU")
        index = self.yandex_language_combo.findData(lang_code)
        if index != -1:
            self.yandex_language_combo.setCurrentIndex(index)

        model = yandex_settings.get("model", "general")
        index = self.yandex_model_combo.findData(model)
        if index != -1:
            self.yandex_model_combo.setCurrentIndex(index)

        audio_format = yandex_settings.get("audio_format", "lpcm")
        index = self.yandex_audio_format_combo.findData(audio_format)
        if index != -1:
            self.yandex_audio_format_combo.setCurrentIndex(index)

        sample_rate = yandex_settings.get("sample_rate_hertz", "0")  # 0 для авто
        index = self.yandex_sample_rate_combo.findData(str(sample_rate))
        if index != -1:
            self.yandex_sample_rate_combo.setCurrentIndex(index)

        use_backend = yandex_settings.get("use_backend", False)
        self.use_backend_checkbox.setChecked(use_backend)

        # User token из зашифрованного хранилища
        backend_settings = self.settings_manager.get_setting(
            "voice_recognition.backend", {}
        )
        self.user_token_edit.setText(
            user_token or backend_settings.get("user_token", "")
        )

        # Streaming настройки
        try:
            streaming_settings = self.settings_manager.get_setting(
                "voice_recognition.streaming", {}
            )
            if hasattr(self, "streaming_chunk_ms_spin"):
                self.streaming_chunk_ms_spin.setValue(
                    int(streaming_settings.get("target_chunk_ms", 400))
                )
            if hasattr(self, "streaming_limit_enabled_checkbox"):
                self.streaming_limit_enabled_checkbox.setChecked(
                    bool(streaming_settings.get("limit_enabled", True))
                )
            if hasattr(self, "streaming_max_session_sec_spin"):
                self.streaming_max_session_sec_spin.setValue(
                    int(streaming_settings.get("max_session_seconds", 300))
                )
            if hasattr(self, "streaming_auto_reload_checkbox"):
                self.streaming_auto_reload_checkbox.setChecked(
                    bool(streaming_settings.get("auto_reload_enabled", True))
                )
            if hasattr(self, "streaming_soft_session_sec_spin"):
                self.streaming_soft_session_sec_spin.setValue(
                    int(streaming_settings.get("soft_session_seconds", 290))
                )
        except Exception:
            pass
        load_recording_limit(self, self.settings_manager, "yandex")

        self._on_use_backend_toggled(
            use_backend, _save=False
        )  # Не сохраняем при первоначальной загрузке
        # Восстанавливаем способ аутентификации
        auth_method = yandex_settings.get("auth_method", "")
        if auth_method == "iam" or (not api_key and iam_token):
            self.auth_iam_radio.setChecked(True)
        else:
            self.auth_api_radio.setChecked(True)
        # Применяем требования к полям для загруженного режима
        try:
            self._apply_mode_requirements(self.yandex_mode_combo.currentData())
        except Exception:
            pass
        self._update_requirements_text()
        self._update_required_markers()

    def save_specific_settings(self):
        """Сохраняет специфичные для Yandex и бэкенда настройки.

        Секретные данные (api_key, iam_token, folder_id, user_token)
        сохраняются в зашифрованном виде через secrets_config.
        """
        if not self.is_valid():
            return

        # Получаем секретные значения
        api_key = self.yandex_api_key_edit.text().strip()
        iam_token = (
            getattr(self, "yandex_iam_token_edit", QLineEdit()).text().strip()
            if hasattr(self, "yandex_iam_token_edit")
            else ""
        )
        folder_id = (
            getattr(self, "yandex_folder_id_edit", QLineEdit()).text().strip()
            if hasattr(self, "yandex_folder_id_edit")
            else ""
        )
        user_token = self.user_token_edit.text().strip()

        # Сохраняем секреты в зашифрованное хранилище
        if _SECRETS_AVAILABLE:
            if api_key:
                secrets.set("YANDEX_API_KEY", api_key)
            if iam_token:
                secrets.set("YANDEX_IAM_TOKEN", iam_token)
            if folder_id:
                secrets.set("YANDEX_FOLDER_ID", folder_id)
            if user_token:
                secrets.set("SCREPH_USER_TOKEN", user_token)

            # Сохраняем зашифрованный файл
            if save_secrets():
                logger.info("Секреты сохранены в зашифрованном виде")
            else:
                logger.warning("Не удалось сохранить зашифрованные секреты")
        else:
            logger.warning(
                "secrets_config недоступен - секреты НЕ сохранены безопасно!"
            )

        # Сохраняем НЕсекретные настройки в обычный конфиг
        # (api_key и др. НЕ включаем - они в зашифрованном хранилище)
        settings_to_update = {
            "voice_recognition": {
                "yandex": {
                    "mode": self.yandex_mode_combo.currentData(),
                    # Секретные поля НЕ сохраняем в открытый конфиг
                    # "api_key": "", "iam_token": "", "folder_id": "",
                    "language_code": self.yandex_language_combo.currentData(),
                    "model": self.yandex_model_combo.currentData(),
                    "audio_format": self.yandex_audio_format_combo.currentData(),
                    "sample_rate_hertz": self.yandex_sample_rate_combo.currentData(),
                    "use_backend": self.use_backend_checkbox.isChecked(),
                    "auth_method": "iam" if self.auth_iam_radio.isChecked() else "api",
                },
                "streaming": {
                    "target_chunk_ms": (
                        int(
                            getattr(self, "streaming_chunk_ms_spin", QSpinBox()).value()
                        )
                        if hasattr(self, "streaming_chunk_ms_spin")
                        else 400
                    ),
                    "limit_enabled": (
                        bool(
                            getattr(
                                self, "streaming_limit_enabled_checkbox", QCheckBox()
                            ).isChecked()
                        )
                        if hasattr(self, "streaming_limit_enabled_checkbox")
                        else True
                    ),
                    "max_session_seconds": (
                        int(
                            getattr(
                                self, "streaming_max_session_sec_spin", QSpinBox()
                            ).value()
                        )
                        if hasattr(self, "streaming_max_session_sec_spin")
                        else 300
                    ),
                    "auto_reload_enabled": (
                        bool(
                            getattr(
                                self, "streaming_auto_reload_checkbox", QCheckBox()
                            ).isChecked()
                        )
                        if hasattr(self, "streaming_auto_reload_checkbox")
                        else True
                    ),
                    "soft_session_seconds": (
                        int(
                            getattr(
                                self, "streaming_soft_session_sec_spin", QSpinBox()
                            ).value()
                        )
                        if hasattr(self, "streaming_soft_session_sec_spin")
                        else 290
                    ),
                },
                "backend": {
                    # user_token НЕ сохраняем в открытый конфиг
                },
            }
        }

        self.settings_manager.update_settings(settings_to_update)
        save_recording_limit(
            self.settings_manager,
            "yandex",
            self.recording_max_duration_spin.value(),
        )
        use_backend_status = settings_to_update["voice_recognition"]["yandex"][
            "use_backend"
        ]
        logger.info(f"Настройки Yandex сохранены. use_backend: {use_backend_status}")

    def _update_requirements_text(self):
        try:
            mode = self.yandex_mode_combo.currentData()
            use_backend = self.use_backend_checkbox.isChecked()
            auth = "iam" if self.auth_iam_radio.isChecked() else "api"
            if use_backend:
                text = self.tr("Режим бэкенда: локальные ключи не требуются.")
            elif mode in ("sdk", "streaming"):
                text = self.tr("Режим {}: обязателен API‑ключ.").format(mode)
                if auth == "iam":
                    text += " " + self.tr("IAM‑токен в этих режимах не используется.")
            elif mode == "async":
                if auth == "api":
                    text = self.tr(
                        "Режим async: обязателен API‑ключ (или IAM‑токен + Folder ID)."
                    )
                else:
                    text = self.tr(
                        "Режим async: обязательны IAM‑токен и Folder ID (или используйте API‑ключ)."
                    )
            else:
                text = self.tr("Неизвестный режим: используйте API‑ключ.")
            self.requirements_label.setText(text)
        except Exception:
            pass

    def _toggle_yandex_guide(self):
        try:
            vis = not self.yandex_guide_label.isVisible()
            self.yandex_guide_label.setVisible(vis)
            self.yandex_guide_toggle_button.setText(
                self.tr("Скрыть гайд")
                if vis
                else self.tr("Показать гайд по API ключу/IAM")
            )
        except Exception:
            pass

    def _on_mode_changed(self, index: int):
        try:
            mode = self.yandex_mode_combo.itemData(index)
            self._apply_mode_requirements(mode)
            self._update_requirements_text()
            self._update_required_markers()
        except Exception:
            pass

    def _on_iam_text_changed(self, text: str):
        try:
            mode = self.yandex_mode_combo.currentData()
            if hasattr(self, "yandex_folder_id_edit"):
                self.yandex_folder_id_edit.setEnabled(
                    bool(text.strip()) and mode == "async"
                )
            self._update_requirements_text()
            self._update_required_markers()
        except Exception:
            pass

    def _on_auth_method_changed(self):
        try:
            self._apply_mode_requirements(self.yandex_mode_combo.currentData())
            use_backend = self.use_backend_checkbox.isChecked()
            mode = self.yandex_mode_combo.currentData()
            auth_iam = self.auth_iam_radio.isChecked()
            # Сброс
            if hasattr(self, "required_marker_api"):
                self.required_marker_api.setText("")
            if hasattr(self, "required_marker_iam"):
                self.required_marker_iam.setText("")
            if hasattr(self, "required_marker_folder"):
                self.required_marker_folder.setText("")

            if use_backend:
                return

            if mode in ("sdk", "streaming"):
                # Обязателен API‑ключ
                if hasattr(self, "required_marker_api"):
                    self.required_marker_api.setText("*")
                    self.required_marker_api.setToolTip(
                        self.tr("Обязательное поле для выбранного режима")
                    )
            elif mode == "async":
                if auth_iam:
                    if hasattr(self, "required_marker_iam"):
                        self.required_marker_iam.setText("*")
                        self.required_marker_iam.setToolTip(
                            self.tr("Обязательное поле для режима Async (IAM)")
                        )
                    if hasattr(self, "required_marker_folder"):
                        self.required_marker_folder.setText("*")
                        self.required_marker_folder.setToolTip(
                            self.tr("Обязательное поле для режима Async (Folder ID)")
                        )
                else:
                    if hasattr(self, "required_marker_api"):
                        self.required_marker_api.setText("*")
                        self.required_marker_api.setToolTip(
                            self.tr("Обязательное поле для режима Async (API‑ключ)")
                        )
        except Exception:
            pass

    def _update_required_markers(self):
        # Helper to trigger update if needed, logic is mainly in _on_auth_method_changed
        self._on_auth_method_changed()

    def check_yandex_api_key(self):
        """Проверяет валидность API-ключа Yandex (примерная реализация)."""
        api_key = self.yandex_api_key_edit.text().strip()
        if not api_key:
            QMessageBox.warning(
                self, self.tr("Проверка ключа Yandex"), self.tr("API-ключ не введен.")
            )
            return

        self.key_status_label.setText(self.tr("Проверка..."))
        self.check_yandex_key_button.setEnabled(False)

        # Создаем воркер и поток для проверки ключа
        self.check_thread = QThread()
        self.key_validator = YandexKeyValidator(api_key)
        self.key_validator.moveToThread(self.check_thread)

        self.check_thread.started.connect(self.key_validator.run)
        self.key_validator.finished.connect(self.on_key_check_finished)

        self.check_thread.start()

    def on_key_check_finished(self, is_valid, message):
        """Обработчик завершения проверки ключа."""
        if is_valid:
            self.key_status_label.setText(
                self.tr(f"<font color='green'>{self.tr('Ключ валиден')}</font>")
            )
        else:
            self.key_status_label.setText(
                self.tr(
                    f"<font color='red'>{self.tr('Ключ невалиден:')} {message}</font>"
                )
            )

        self.check_yandex_key_button.setEnabled(True)
        self.check_thread.quit()
        self.check_thread.wait()

    def _is_valid_folder_id(self, folder_id: str) -> bool:
        """Проверяет формат Folder ID: допускает UUID и Yandex-подобный идентификатор (строка из [a-z0-9], 20-64 символов)."""
        import re

        uuid_re = re.compile(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
        )
        yandex_id_re = re.compile(r"^[a-z0-9]{20,64}$")
        return bool(uuid_re.match(folder_id) or yandex_id_re.match(folder_id))

    def check_yandex_iam_and_folder(self):
        """Проверяет валидность IAM-токена и/или Api-Key и Folder ID через Resource Manager."""
        import requests

        token = self.yandex_iam_token_edit.text().strip()
        api_key = self.yandex_api_key_edit.text().strip()
        folder_id = self.yandex_folder_id_edit.text().strip()

        if not folder_id or not self._is_valid_folder_id(folder_id):
            self.yandex_folder_id_edit.setStyleSheet("border: 1px solid red;")
            self.iam_status_label.setText(
                self.tr("<font color='red'>Неверный формат Folder ID</font>")
            )
            return
        else:
            self.yandex_folder_id_edit.setStyleSheet("")

        url = f"https://resource-manager.api.cloud.yandex.net/resource-manager/v1/folders/{folder_id}"

        if token:
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = requests.get(url, headers=headers, timeout=10)
                if resp.status_code == 200:
                    self.iam_status_label.setText(
                        self.tr("<font color='green'>IAM/Folder валидны</font>")
                    )
                    return
                elif resp.status_code == 401:
                    self.iam_status_label.setText(
                        self.tr("<font color='red'>IAM-токен невалиден (401)</font>")
                    )
                elif resp.status_code == 404:
                    self.iam_status_label.setText(
                        self.tr("<font color='red'>Folder ID не найден (404)</font>")
                    )
                else:
                    self.iam_status_label.setText(
                        self.tr(
                            f"<font color='orange'>Ответ: {resp.status_code}</font>"
                        )
                    )
            except requests.exceptions.RequestException as e:
                self.iam_status_label.setText(
                    self.tr(f"<font color='red'>Ошибка: {e}</font>")
                )

        if api_key:
            headers = {"Authorization": f"Api-Key {api_key}"}
            try:
                resp = requests.get(url, headers=headers, timeout=10)
                if resp.status_code == 200:
                    self.iam_status_label.setText(
                        self.tr("<font color='green'>Api-Key/Folder валидны</font>")
                    )
                elif resp.status_code == 401:
                    self.iam_status_label.setText(
                        self.tr("<font color='red'>API-ключ невалиден (401)</font>")
                    )
                elif resp.status_code == 404:
                    self.iam_status_label.setText(
                        self.tr("<font color='red'>Folder ID не найден (404)</font>")
                    )
            except requests.exceptions.RequestException:
                pass

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._init_tooltips()


class YandexKeyValidator(QObject):
    finished = Signal(bool, str)

    def __init__(self, api_key):
        super().__init__()
        self.api_key = api_key

    def run(self):
        import grpc, os, sys

        try:
            stt_root = os.path.join(
                os.path.dirname(__file__), "../../../recognizers/stt_v3"
            )
            sys.path.append(os.path.normpath(stt_root))
            from yandex.cloud.ai.stt.v3 import (
                stt_service_pb2_grpc as stt_service_pb2_grpc,
                stt_service_pb2 as stt_service_pb2,
            )

            cred = grpc.ssl_channel_credentials()
            channel = grpc.secure_channel("stt.api.cloud.yandex.net:443", cred)
            stub = stt_service_pb2_grpc.AsyncRecognizerStub(channel)
            metadata = (("authorization", f"Api-Key {self.api_key}"),)
            req = stt_service_pb2.GetRecognitionRequest(
                operation_id="nonexistent-operation"
            )
            try:
                it = stub.GetRecognition(req, metadata=metadata, timeout=5)
                for _ in it:
                    break
                self.finished.emit(True, "")
            except grpc.RpcError as e:
                if e.code() == grpc.StatusCode.UNAUTHENTICATED:
                    self.finished.emit(
                        False, self.tr("Неверный API ключ (UNAUTHENTICATED)")
                    )
                else:
                    self.finished.emit(
                        True, f"{self.tr('Ключ валиден, код')}: {e.code().name}"
                    )
        except Exception as e:
            self.finished.emit(False, str(e))


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys

    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
    )
    window = YandexSettingsTab()
    window.setWindowTitle(window.tr("Тест вкладки настроек Yandex"))
    window.show()
    sys.exit(app.exec())
