"""
Settings tab for Yandex SpeechKit.
"""

from __future__ import annotations

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
from typing import Any
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QPushButton,
    QLabel,
    QHBoxLayout,
    QCheckBox,
    QRadioButton,
    QButtonGroup,
    QSpinBox,
    QSizePolicy,
    QScrollArea,
    QToolButton,
)
from PySide6.QtCore import Signal, QThread, QObject, Qt, QEvent
from PySide6.QtGui import QMovie, QPixmap

try:
    from gui.api_key_helper import attach_provider_key_help
except ImportError:

    def attach_provider_key_help(*args, **kwargs):
        return None, None

from ui_common.scroll_area import install_scroll_area_content_guard

try:
    from settings_modules.tabs.base_settings_tab import apply_spinbox_max_width
except ImportError:

    def apply_spinbox_max_width(spinbox, *_args, **_kwargs):
        return spinbox

from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    retranslate_recording_limit_row,
)
from voice_control.utils.safe_logging import safe_config_summary
from utils.secret_types import SecretBackendError
from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
    YandexRecognizerSettingsViewModel,
)

# Import of the secrets encryption system
try:
    from utils.secrets_config import secrets, save_secrets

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
        self.use_backend_checkbox.setVisible(False)
        self.label_user_token.setVisible(False)
        self.user_token_edit.setVisible(False)
        # Connect the handlers for changes of the mode and authentication fields
        try:
            self.yandex_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
            self.yandex_iam_token_edit.textChanged.connect(self._on_iam_text_changed)
            self.auth_method_group.buttonToggled.connect(self._on_auth_method_changed)
        except Exception:
            pass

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

        self.auth_group = QGroupBox()
        auth_layout = QFormLayout(self.auth_group)
        auth_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        auth_layout.setContentsMargins(8, 8, 8, 8)
        auth_layout.setSpacing(8)

        self.setup_hint_label = QLabel()
        self.setup_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.setup_hint_label.setWordWrap(True)
        make_secondary(self.setup_hint_label)
        auth_layout.addRow("", self.setup_hint_label)
        self.secret_persistence_hint_label = QLabel()
        self.secret_persistence_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.secret_persistence_hint_label.setWordWrap(True)
        make_secondary(self.secret_persistence_hint_label)
        auth_layout.addRow("", self.secret_persistence_hint_label)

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
        self.yandex_api_key_edit.setClearButtonEnabled(True)
        api_key_layout = QHBoxLayout()
        api_key_layout.addWidget(self.yandex_api_key_edit)
        self.check_yandex_key_button = QPushButton()
        self.check_yandex_key_button.clicked.connect(self.check_yandex_api_key)
        api_key_layout.addWidget(self.check_yandex_key_button)
        self.required_marker_api = QLabel("")
        self.required_marker_api.setStyleSheet("color:#d9534f;font-weight:bold;")
        attach_provider_key_help(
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
        self.key_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.label_key_status = QLabel()
        auth_layout.addRow(self.label_key_status, self.key_status_label)

        self.yandex_iam_token_edit = QLineEdit()
        self.yandex_iam_token_edit.setEchoMode(QLineEdit.Password)
        self.yandex_iam_token_edit.setClearButtonEnabled(True)
        iam_layout = QHBoxLayout()
        iam_layout.addWidget(self.yandex_iam_token_edit)
        self.required_marker_iam = QLabel("")
        self.required_marker_iam.setStyleSheet("color:#d9534f;font-weight:bold;")
        attach_provider_key_help(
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
        self.iam_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.label_iam_status = QLabel()
        auth_layout.addRow(self.label_iam_status, self.iam_status_label)

        self.check_iam_button = QPushButton()
        self.check_iam_button.clicked.connect(self.check_yandex_iam_and_folder)
        auth_layout.addRow(QLabel(), self.check_iam_button)

        self.use_backend_checkbox = QCheckBox()
        self.use_backend_checkbox.toggled.connect(self._on_use_backend_toggled)
        auth_layout.addRow(self.use_backend_checkbox)

        self.user_token_edit = QLineEdit()
        self.user_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_token_edit.setClearButtonEnabled(True)
        self.label_user_token = QLabel()
        auth_layout.addRow(self.label_user_token, self.user_token_edit)

        self.requirements_label = QLabel()
        self.requirements_label.setTextFormat(Qt.TextFormat.PlainText)
        self.requirements_label.setWordWrap(True)
        make_secondary(self.requirements_label)
        self.label_requirements = QLabel()
        auth_layout.addRow(self.label_requirements, self.requirements_label)

        self.yandex_guide_toggle_button = QToolButton()
        self.yandex_guide_toggle_button.setCheckable(True)
        self.yandex_guide_toggle_button.setChecked(False)
        self.yandex_guide_toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.yandex_guide_toggle_button.setArrowType(Qt.ArrowType.RightArrow)
        auth_layout.addRow(self.yandex_guide_toggle_button)
        self.yandex_guide_label = QLabel()
        self.yandex_guide_label.setWordWrap(True)
        make_secondary(self.yandex_guide_label)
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

        # Finish the scroll area
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        layout.addWidget(scroll)

        self.retranslate_ui()
        self._init_tooltips()
        self._apply_layout_standards()
        apply_spinbox_max_width(self, 120)
        try:
            self.yandex_guide_toggle_button.toggled.connect(
                self._toggle_yandex_guide
            )
        except Exception:
            pass

        # Init state
        if not self.auth_api_radio.isChecked() and not self.auth_iam_radio.isChecked():
            self.auth_api_radio.setChecked(True)

        self._update_requirements_text()
        self._update_required_markers()
        self._update_group_visibility()

    def _populate_yandex_options(self):
        self.yandex_mode_combo.addItem(self.tr("Обычный (Batch)"), "sdk")
        self.yandex_mode_combo.addItem(self.tr("Потоковый (Streaming)"), "streaming")
        self.yandex_mode_combo.addItem(
            self.tr("Обычный для файла (Full data)"),
            "async",
        )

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
        self.setup_hint_label.setText(
            self.tr(
                "Для обычного и потокового распознавания нужны учётные данные Yandex Cloud. "
                "Требования к выбранному способу входа указаны ниже."
            )
        )
        self.secret_persistence_hint_label.setText(
            self.tr(
                "Секреты хранятся в системном защищённом хранилище. Пустое поле "
                "не удаляет ранее сохранённый секрет."
            )
        )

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
        self._update_yandex_guide_toggle_text()

        self.label_language.setText(self.tr("Язык:"))
        self.label_model.setText(self.tr("Модель:"))
        self.label_audio_format.setText(self.tr("Формат аудио:"))
        self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        retranslate_recording_limit_row(self)

        self.label_chunk_ms.setText(self.tr("Тайминг чанка (мс):"))
        self.label_limit_enabled.setText(self.tr("Ограничивать длительность сеанса распознавания"))
        self.streaming_limit_enabled_checkbox.setText(self.tr("Включено"))
        self.label_max_session.setText(self.tr("Макс. длительность (сек):"))
        self.label_auto_reload.setText(self.tr("Автоперезапуск сеанса распознавания"))
        self.streaming_auto_reload_checkbox.setText(self.tr("Включено"))
        self.label_soft_session.setText(self.tr("Мягкий перезапуск (сек):"))

        # Update combo texts
        self.yandex_mode_combo.setItemText(0, self.tr("Обычный (Batch)"))
        self.yandex_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.yandex_mode_combo.setItemText(
            2,
            self.tr("Обычный для файла (Full data)"),
        )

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
            self.tr("Ограничивать длительность потокового сеанса распознавания")
        )
        self.streaming_max_session_sec_spin.setToolTip(
            self.tr("Максимальная длительность одного потокового сеанса распознавания (сек)")
        )
        self.streaming_auto_reload_checkbox.setToolTip(
            self.tr("Автоматически перезапускать потоковый сеанс распознавания")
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
        if hasattr(self, "yandex_guide_toggle_button"):
            self.yandex_guide_toggle_button.setSizePolicy(
                QSizePolicy.Fixed, QSizePolicy.Fixed
            )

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
        if hasattr(field, "itemAt") and hasattr(field, "count"):
            for i in range(field.count()):
                item = field.itemAt(i)
                w = item.widget()
                if w:
                    w.setVisible(visible)
        elif hasattr(field, "setVisible"):
            field.setVisible(visible)

    def _load_secret(self, name: str) -> str:
        secret_name = {
            "api_key": "YANDEX_API_KEY",
            "iam_token": "YANDEX_IAM_TOKEN",
            "folder_id": "YANDEX_FOLDER_ID",
            "user_token": "SCREPH_USER_TOKEN",
        }.get(str(name or "").strip())
        if not secret_name:
            return ""
        if not _SECRETS_AVAILABLE:
            raise SecretBackendError(secret_name, "secrets_config is unavailable")
        return str(secrets.get(secret_name, "") or "")

    def _save_secrets(self, values: dict[str, str]) -> None:
        if not _SECRETS_AVAILABLE:
            raise SecretBackendError(
                "YANDEX_SECRETS", "secrets_config is unavailable"
            )

        dirty = False
        for field_name, secret_name in {
            "api_key": "YANDEX_API_KEY",
            "iam_token": "YANDEX_IAM_TOKEN",
            "folder_id": "YANDEX_FOLDER_ID",
            "user_token": "SCREPH_USER_TOKEN",
        }.items():
            value = str(values.get(field_name, "") or "").strip()
            if not value:
                continue
            if not secrets.set(secret_name, value):
                raise SecretBackendError(secret_name, "could not store secret")
            dirty = True

        if not dirty:
            return

        if not save_secrets():
            raise SecretBackendError(
                "YANDEX_SECRETS", "could not save secrets to the secure backend"
            )
        logger.info("Yandex secrets saved to the encrypted storage")

    def _apply_view_model(self, view_model: YandexRecognizerSettingsViewModel) -> None:
        mode_index = self.yandex_mode_combo.findData(view_model.mode)
        if mode_index != -1:
            self.yandex_mode_combo.setCurrentIndex(mode_index)

        self.yandex_api_key_edit.setText(view_model.api_key)
        if hasattr(self, "yandex_iam_token_edit"):
            self.yandex_iam_token_edit.setText(view_model.iam_token)
        if hasattr(self, "yandex_folder_id_edit"):
            self.yandex_folder_id_edit.setText(view_model.folder_id)

        lang_index = self.yandex_language_combo.findData(view_model.language_code)
        if lang_index != -1:
            self.yandex_language_combo.setCurrentIndex(lang_index)

        model_index = self.yandex_model_combo.findData(view_model.model)
        if model_index != -1:
            self.yandex_model_combo.setCurrentIndex(model_index)

        audio_format_index = self.yandex_audio_format_combo.findData(
            view_model.audio_format
        )
        if audio_format_index != -1:
            self.yandex_audio_format_combo.setCurrentIndex(audio_format_index)

        sample_rate_index = self.yandex_sample_rate_combo.findData(
            str(view_model.sample_rate_hertz)
        )
        if sample_rate_index != -1:
            self.yandex_sample_rate_combo.setCurrentIndex(sample_rate_index)

        self.use_backend_checkbox.setChecked(False)
        self.user_token_edit.setText(view_model.user_token)
        if hasattr(self, "streaming_chunk_ms_spin"):
            self.streaming_chunk_ms_spin.setValue(view_model.target_chunk_ms)
        if hasattr(self, "streaming_limit_enabled_checkbox"):
            self.streaming_limit_enabled_checkbox.setChecked(view_model.limit_enabled)
        if hasattr(self, "streaming_max_session_sec_spin"):
            self.streaming_max_session_sec_spin.setValue(
                view_model.max_session_seconds
            )
        if hasattr(self, "streaming_auto_reload_checkbox"):
            self.streaming_auto_reload_checkbox.setChecked(
                view_model.auto_reload_enabled
            )
        if hasattr(self, "streaming_soft_session_sec_spin"):
            self.streaming_soft_session_sec_spin.setValue(
                view_model.soft_session_seconds
            )
        if hasattr(self, "recording_max_duration_spin"):
            self.recording_max_duration_spin.setValue(view_model.max_duration)

        if view_model.auth_method == "iam" or (
            not view_model.api_key and view_model.iam_token
        ):
            self.auth_iam_radio.setChecked(True)
        else:
            self.auth_api_radio.setChecked(True)

        self._on_use_backend_toggled(view_model.use_backend, _save=False)
        try:
            self._apply_mode_requirements(self.yandex_mode_combo.currentData())
        except Exception:
            pass
        self._update_requirements_text()
        self._update_required_markers()

    def _current_view_model(self) -> YandexRecognizerSettingsViewModel:
        return YandexRecognizerSettingsViewModel(
            mode=str(self.yandex_mode_combo.currentData() or "sdk"),
            api_key=self.yandex_api_key_edit.text().strip(),
            iam_token=(
                self.yandex_iam_token_edit.text().strip()
                if hasattr(self, "yandex_iam_token_edit")
                else ""
            ),
            folder_id=(
                self.yandex_folder_id_edit.text().strip()
                if hasattr(self, "yandex_folder_id_edit")
                else ""
            ),
            language_code=str(self.yandex_language_combo.currentData() or "ru-RU"),
            model=str(self.yandex_model_combo.currentData() or "general"),
            audio_format=str(self.yandex_audio_format_combo.currentData() or "lpcm"),
            sample_rate_hertz=int(self.yandex_sample_rate_combo.currentData() or 0),
            use_backend=False,
            auth_method="iam" if self.auth_iam_radio.isChecked() else "api",
            user_token=self.user_token_edit.text().strip(),
            target_chunk_ms=(
                int(self.streaming_chunk_ms_spin.value())
                if hasattr(self, "streaming_chunk_ms_spin")
                else 400
            ),
            limit_enabled=(
                bool(self.streaming_limit_enabled_checkbox.isChecked())
                if hasattr(self, "streaming_limit_enabled_checkbox")
                else True
            ),
            max_session_seconds=(
                int(self.streaming_max_session_sec_spin.value())
                if hasattr(self, "streaming_max_session_sec_spin")
                else 300
            ),
            auto_reload_enabled=(
                bool(self.streaming_auto_reload_checkbox.isChecked())
                if hasattr(self, "streaming_auto_reload_checkbox")
                else True
            ),
            soft_session_seconds=(
                int(self.streaming_soft_session_sec_spin.value())
                if hasattr(self, "streaming_soft_session_sec_spin")
                else 290
            ),
            max_duration=self.recording_max_duration_spin.value(),
        )

    def _update_group_visibility(self):
        mode = self.yandex_mode_combo.currentData()
        use_backend = self.use_backend_checkbox.isChecked()
        auth_iam = self.auth_iam_radio.isChecked()
        local_visible = not use_backend
        self._set_row_visible(self.label_mode, self.yandex_mode_combo, local_visible)
        self._set_row_visible(
            self.label_auth_method, self.auth_method_row, local_visible
        )
        self._set_row_visible(
            self.label_api_key,
            self.api_key_row,
            local_visible
            and (
                mode in ("sdk", "streaming")
                or (mode == "async" and not auth_iam)
            ),
        )
        self._set_row_visible(
            self.label_iam_token,
            self.iam_row,
            local_visible and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            self.label_folder_id,
            self.folder_row,
            local_visible and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            self.label_key_status,
            self.key_status_label,
            local_visible
            and (
                mode in ("sdk", "streaming")
                or (mode == "async" and not auth_iam)
            ),
        )
        self._set_row_visible(
            None,
            self.check_yandex_key_button,
            local_visible
            and (
                mode in ("sdk", "streaming")
                or (mode == "async" and not auth_iam)
            ),
        )
        self._set_row_visible(
            self.label_iam_status,
            self.iam_status_label,
            local_visible and (mode == "async" and auth_iam),
        )
        self._set_row_visible(
            None,
            self.check_iam_button,
            local_visible and (mode == "async" and auth_iam),
        )
        self._set_row_visible(self.label_user_token, self.user_token_edit, use_backend)
        self.yandex_guide_toggle_button.setVisible(local_visible)
        self.yandex_guide_label.setVisible(
            local_visible and self.yandex_guide_toggle_button.isChecked()
        )
        self.general_group.setVisible(local_visible)
        self.streaming_group.setVisible(local_visible and mode == "streaming")

    def get_settings(self) -> dict:
        config = self._current_view_model().to_runtime_settings_dict()
        if not config.get("api_key"):
            logger.warning("The Yandex API key is not entered.")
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

        sample_rate = str(config.get("sample_rate_hertz", "0"))  # 0 for auto
        index = self.yandex_sample_rate_combo.findData(sample_rate)
        if index != -1:
            self.yandex_sample_rate_combo.setCurrentIndex(index)

        logger.debug(
            "Yandex settings loaded: %s",
            safe_config_summary(
                config,
                allowed_keys=(
                    "mode",
                    "use_backend",
                    "auth_method",
                    "language_code",
                    "model",
                    "audio_format",
                    "sample_rate_hertz",
                ),
            ),
        )

    def is_valid(self, *, show_message: bool = True) -> bool:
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
                if show_message:
                    notifications.warning(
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
                    if show_message:
                        notifications.warning(
                            self,
                            self.tr("Ошибка Yandex"),
                            self.tr(
                                "Для режима Async при выборе IAM‑аутентификации обязателен IAM‑токен."
                            ),
                        )
                    return False
                if not folder_id:
                    if show_message:
                        notifications.warning(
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
                    if show_message:
                        notifications.warning(
                            self,
                            self.tr("Ошибка Yandex"),
                            self.tr(
                                "Для режима Async при выборе API‑ключа обязателен API‑ключ."
                            ),
                        )
                    return False
                return True

        if not api_key:
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Ошибка Yandex"),
                    self.tr("Введите API‑ключ для Yandex SpeechKit."),
                )
            return False
        return True

    def load_specific_settings(self, settings_manager: Any) -> None:
        """Loads Yandex-specific settings.

        Secret data is loaded from the encrypted secrets_config storage.
        """
        self.settings_manager = settings_manager
        self.setEnabled(True)
        try:
            view_model = YandexRecognizerSettingsViewModel.load(
                self.settings_manager,
                load_secret=self._load_secret,
            )
        except SecretBackendError:
            logger.exception("Failed to read the Yandex secrets")
            self.setEnabled(False)
            notifications.critical(
                self,
                self.tr("Хранилище секретов недоступно"),
                self.tr(
                    "Настройки Yandex заблокированы: не удалось прочитать "
                    "системное хранилище секретов. Подробности записаны в журнал."
                ),
            )
            return
        self._apply_view_model(view_model)

    def save_specific_settings(self, settings_manager: Any | None = None):
        """Saves the settings specific to Yandex and the backend.

        Secret data (api_key, iam_token, folder_id, user_token)
        is saved in encrypted form through secrets_config.
        """
        if not self.is_valid():
            return
        self.settings_manager = settings_manager or getattr(
            self, "settings_manager", None
        )
        if self.settings_manager is None:
            logger.warning("Yandex settings manager is not available for save.")
            return

        view_model = self._current_view_model()
        entered_secrets = (
            view_model.api_key,
            view_model.iam_token,
            view_model.folder_id,
            view_model.user_token,
        )
        if (
            any(str(value or "").strip() for value in entered_secrets)
            and not _SECRETS_AVAILABLE
        ):
            raise SecretBackendError(
                "YANDEX_SECRETS", "secrets_config is unavailable"
            )
        view_model.persist(
            self.settings_manager,
            save_secrets=self._save_secrets if _SECRETS_AVAILABLE else None,
        )
        logger.info(
            "Yandex settings saved. use_backend: %s",
            view_model.use_backend,
        )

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

    def _toggle_yandex_guide(self, *_args):
        self.yandex_guide_toggle_button.setArrowType(
            Qt.ArrowType.DownArrow
            if self.yandex_guide_toggle_button.isChecked()
            else Qt.ArrowType.RightArrow
        )
        self._update_yandex_guide_toggle_text()
        self.yandex_guide_label.setVisible(
            (not self.use_backend_checkbox.isChecked())
            and self.yandex_guide_toggle_button.isChecked()
        )

    def _update_yandex_guide_toggle_text(self) -> None:
        self.yandex_guide_toggle_button.setText(
            self.tr("Скрыть гайд по API ключу/IAM")
            if self.yandex_guide_toggle_button.isChecked()
            else self.tr("Показать гайд по API ключу/IAM")
        )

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

    def _on_auth_method_changed(self, *_args):
        try:
            self._apply_mode_requirements(self.yandex_mode_combo.currentData())
            use_backend = self.use_backend_checkbox.isChecked()
            mode = self.yandex_mode_combo.currentData()
            auth_iam = self.auth_iam_radio.isChecked()
            # Reset
            if hasattr(self, "required_marker_api"):
                self.required_marker_api.setText("")
            if hasattr(self, "required_marker_iam"):
                self.required_marker_iam.setText("")
            if hasattr(self, "required_marker_folder"):
                self.required_marker_folder.setText("")

            if use_backend:
                return

            if mode in ("sdk", "streaming"):
                # An API key is required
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
        """Checks the validity of a Yandex API key (approximate implementation)."""
        api_key = self.yandex_api_key_edit.text().strip()
        if not api_key:
            notifications.warning(
                self, self.tr("Проверка ключа Yandex"), self.tr("API-ключ не введен.")
            )
            return

        self.key_status_label.setText(self.tr("Проверка..."))
        self.check_yandex_key_button.setEnabled(False)

        # Create a worker and a thread for checking the key
        self.check_thread = QThread()
        self.key_validator = YandexKeyValidator(api_key)
        self.key_validator.moveToThread(self.check_thread)

        self.check_thread.started.connect(self.key_validator.run)
        self.key_validator.finished.connect(self.on_key_check_finished)

        self.check_thread.start()

    def on_key_check_finished(self, is_valid, message):
        """Key check completion handler."""
        if is_valid:
            self.key_status_label.setText(
                self.tr("<font color='green'>Ключ валиден</font>")
            )
        else:
            self.key_status_label.setText(
                self.tr("<font color='red'>Ключ невалиден: {}</font>").format(
                    message
                )
            )

        self.check_yandex_key_button.setEnabled(True)
        self.check_thread.quit()
        self.check_thread.wait()

    def _is_valid_folder_id(self, folder_id: str) -> bool:
        """Checks the Folder ID format: accepts a UUID and a Yandex-like identifier (a string of [a-z0-9], 20-64 characters)."""
        import re

        uuid_re = re.compile(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
        )
        yandex_id_re = re.compile(r"^[a-z0-9]{20,64}$")
        return bool(uuid_re.match(folder_id) or yandex_id_re.match(folder_id))

    def check_yandex_iam_and_folder(self):
        """Checks the validity of an IAM token and/or Api-Key and Folder ID through Resource Manager."""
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
                        self.tr("<font color='orange'>Ответ: {}</font>").format(
                            resp.status_code
                        )
                    )
            except requests.exceptions.RequestException as e:
                self.iam_status_label.setText(
                    self.tr("<font color='red'>Ошибка: {}</font>").format(e)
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
        try:
            import grpc

            from yandex.cloud.ai.stt.v3 import (
                stt_service_pb2_grpc as stt_service_pb2_grpc,
                stt_service_pb2 as stt_service_pb2,
            )

            cred = grpc.ssl_channel_credentials()
            with grpc.secure_channel("stt.api.cloud.yandex.net:443", cred) as channel:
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
                    elif e.code() == grpc.StatusCode.NOT_FOUND:
                        valid_code_label = self.tr("Ключ валиден, код")
                        self.finished.emit(
                            True, f"{valid_code_label}: {e.code().name}"
                        )
                    else:
                        self.finished.emit(False, e.code().name)
        except Exception as e:
            self.finished.emit(False, str(e))


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys
    from PySide6.QtCore import QCoreApplication

    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; max-width: 300px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }\n"
        "QComboBox QAbstractItemView { max-width: 300px; }"
    )
    window = YandexSettingsTab()
    window.setWindowTitle(
        QCoreApplication.translate(
            "YandexSettingsTab",
            "Тест вкладки настроек Yandex",
        )
    )
    window.show()
    sys.exit(app.exec())
