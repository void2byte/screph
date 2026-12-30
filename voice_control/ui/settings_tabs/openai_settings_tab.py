"""Settings tab for OpenAI speech recognition."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
import hashlib
from typing import Any

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from ui_common.scroll_area import install_scroll_area_content_guard

from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    retranslate_recording_limit_row,
)
from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
    OpenAIRecognizerSettingsViewModel,
)
from voice_control.session.adapters.openai import (
    OPENAI_BATCH_MODEL_CATALOG,
    OPENAI_FINAL_REVIEW_MODELS,
    OPENAI_REALTIME_TRANSCRIPTION_MODEL,
    OPENAI_REALTIME_TRANSCRIPTION_MODELS,
    normalize_openai_hint_values,
)
from voice_control.utils.openai_speech import (
    get_litellm_provider_id,
    is_openai_transcription_model,
    list_visible_openai_speech_models,
    resolve_litellm_provider_api_key,
    resolve_openai_voice_api_key,
)
from voice_control.utils.litellm_provider_presets import (
    format_expected_env_names,
    get_litellm_model_placeholder,
    get_litellm_provider_preset,
)
from voice_control.utils.litellm_provider_validation import (
    validate_litellm_provider_settings,
)
from voice_control.utils.litellm_connection_probe import (
    build_litellm_transcription_debug_example,
    probe_litellm_transcription_connection,
)
from utils.secret_types import SecretBackendError

try:
    from gui.api_key_helper import attach_provider_key_help
except ImportError:

    def attach_provider_key_help(*args, **kwargs):
        return None, None

try:
    from utils.secrets_config import delete_secret, get_secret, set_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

    def get_secret(key: str, default: str = "") -> str:
        raise SecretBackendError(key, "secrets_config is unavailable")

    def set_secret(key: str, value: str) -> bool:
        return False

    def delete_secret(key: str) -> bool:
        return False


logger = logging.getLogger(__name__)


def _api_key_fingerprint(value: Any) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return "missing"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


class _OpenAISpeechCheckWorker(QThread):
    check_finished = Signal(bool, str, object, str)

    def __init__(self, use_separate_key: bool, override_key: str, parent=None):
        super().__init__(parent)
        self.use_separate_key = bool(use_separate_key)
        self.override_key = str(override_key or "").strip()

    def run(self):
        resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key,
            override_key=self.override_key,
        )
        if not resolution.api_key:
            self.check_finished.emit(
                False,
                "OpenAI API key is missing.",
                [],
                resolution.source,
            )
            return

        models, error_message = list_visible_openai_speech_models(
            resolution.api_key,
            force_refresh=True,
        )
        if error_message:
            self.check_finished.emit(False, error_message, models, resolution.source)
            return

        if not models:
            self.check_finished.emit(
                False,
                "OpenAI key is valid, but speech models are not visible.",
                [],
                resolution.source,
            )
            return

        source_label = (
            "voice override key"
            if resolution.source == "voice_override"
            else "main LLM OpenAI connection key"
        )
        message = (
            f"OpenAI Speech is available via {source_label}. "
            f"Visible models: {', '.join(models)}"
        )
        self.check_finished.emit(True, message, models, resolution.source)


class _LiteLLMSpeechCheckWorker(QThread):
    check_finished = Signal(bool, str, str, str, str)

    def __init__(
        self,
        *,
        model_id: str,
        custom_llm_provider: str,
        provider_api_key: str,
        api_base: str,
        api_version: str,
        language: str,
        max_retries: int,
        parent=None,
    ):
        super().__init__(parent)
        self.model_id = str(model_id or "").strip()
        self.custom_llm_provider = str(custom_llm_provider or "").strip()
        self.provider_api_key = str(provider_api_key or "").strip()
        self.api_base = str(api_base or "").strip()
        self.api_version = str(api_version or "").strip()
        self.language = str(language or "").strip()
        self.max_retries = int(max_retries or 0)

    def run(self):
        result = probe_litellm_transcription_connection(
            model_id=self.model_id,
            custom_llm_provider=self.custom_llm_provider,
            provider_api_key=self.provider_api_key,
            api_base=self.api_base,
            api_version=self.api_version,
            language=self.language,
            max_retries=self.max_retries,
        )
        self.check_finished.emit(
            result.ok,
            result.message,
            result.status,
            result.provider_id,
            result.key_source,
        )


class OpenAISettingsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._check_worker = None
        self._refresh_request_key = ""
        self._show_feedback_after_refresh = False
        self._preferred_model_id = "auto"
        self._visible_models: list[str] = []
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        layout.addWidget(scroll)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(12, 12, 12, 12)
        content_layout.setSpacing(10)

        self.auth_group = QGroupBox()
        auth_layout = QFormLayout(self.auth_group)
        auth_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        auth_layout.setContentsMargins(8, 8, 8, 8)
        auth_layout.setSpacing(8)

        self.setup_hint_label = QLabel()
        self.setup_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.setup_hint_label.setWordWrap(True)
        make_secondary(self.setup_hint_label)
        auth_layout.addRow(self.setup_hint_label)

        self.use_separate_key_checkbox = QCheckBox()
        auth_layout.addRow(self.use_separate_key_checkbox)

        self.voice_key_edit = QLineEdit()
        self.voice_key_edit.setEchoMode(QLineEdit.Password)
        self.voice_key_edit.setClearButtonEnabled(True)
        self.voice_key_edit.setMinimumWidth(280)
        voice_key_row = QHBoxLayout()
        voice_key_row.addWidget(self.voice_key_edit)
        self.voice_key_visibility_button = self._create_key_visibility_button(
            self.voice_key_edit
        )
        voice_key_row.addWidget(self.voice_key_visibility_button)
        attach_provider_key_help(voice_key_row, "openai", self)
        self.check_access_button = QPushButton()
        self.check_access_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        voice_key_row.addWidget(self.check_access_button)
        self.voice_key_label = QLabel()
        auth_layout.addRow(self.voice_key_label, voice_key_row)

        self.key_source_status_label = QLabel()
        self.key_source_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.key_source_status_label.setWordWrap(True)
        make_secondary(self.key_source_status_label)
        self.key_source_label = QLabel()
        auth_layout.addRow(self.key_source_label, self.key_source_status_label)

        self.visible_models_label = QLabel()
        self.visible_models_label.setTextFormat(Qt.TextFormat.PlainText)
        self.visible_models_label.setWordWrap(True)
        make_secondary(self.visible_models_label)
        self.available_models_title = QLabel()
        auth_layout.addRow(self.available_models_title, self.visible_models_label)

        self.provider_group = QGroupBox()
        provider_layout = QFormLayout(self.provider_group)
        provider_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        provider_layout.setContentsMargins(8, 8, 8, 8)
        provider_layout.setSpacing(8)

        self.provider_hint_label = QLabel()
        self.provider_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.provider_hint_label.setWordWrap(True)
        make_secondary(self.provider_hint_label)
        provider_layout.addRow("", self.provider_hint_label)

        self.provider_name_value = QLabel()
        self.provider_name_value.setTextFormat(Qt.TextFormat.PlainText)
        self.provider_name_label = QLabel()
        provider_layout.addRow(self.provider_name_label, self.provider_name_value)

        self.provider_env_value = QLabel()
        self.provider_env_value.setTextFormat(Qt.TextFormat.PlainText)
        self.provider_env_value.setWordWrap(True)
        self.provider_env_label = QLabel()
        provider_layout.addRow(self.provider_env_label, self.provider_env_value)

        self.custom_provider_edit = QLineEdit()
        self.custom_provider_edit.setClearButtonEnabled(True)
        self.custom_provider_label = QLabel()
        provider_layout.addRow(self.custom_provider_label, self.custom_provider_edit)

        self.provider_key_edit = QLineEdit()
        self.provider_key_edit.setEchoMode(QLineEdit.Password)
        self.provider_key_edit.setClearButtonEnabled(True)
        provider_key_row = QHBoxLayout()
        provider_key_row.addWidget(self.provider_key_edit)
        self.provider_key_visibility_button = self._create_key_visibility_button(
            self.provider_key_edit
        )
        provider_key_row.addWidget(self.provider_key_visibility_button)
        self.provider_key_label = QLabel()
        provider_layout.addRow(self.provider_key_label, provider_key_row)

        self.api_base_edit = QLineEdit()
        self.api_base_edit.setClearButtonEnabled(True)
        self.api_base_label = QLabel()
        provider_layout.addRow(self.api_base_label, self.api_base_edit)

        self.api_version_edit = QLineEdit()
        self.api_version_edit.setClearButtonEnabled(True)
        self.api_version_label = QLabel()
        provider_layout.addRow(self.api_version_label, self.api_version_edit)

        self.max_retries_spin = QSpinBox()
        self.max_retries_spin.setRange(0, 10)
        self.max_retries_label = QLabel()
        provider_layout.addRow(self.max_retries_label, self.max_retries_spin)

        self.effective_config_value = QLabel()
        self.effective_config_value.setTextFormat(Qt.TextFormat.PlainText)
        self.effective_config_value.setWordWrap(True)
        self.effective_config_label = QLabel()
        provider_layout.addRow(self.effective_config_label, self.effective_config_value)

        provider_actions = QHBoxLayout()
        provider_actions.setContentsMargins(0, 0, 0, 0)
        self.copy_request_example_button = QPushButton()
        provider_actions.addWidget(self.copy_request_example_button)
        provider_actions.addStretch()
        provider_layout.addRow("", provider_actions)

        self.settings_group = QGroupBox()
        settings_layout = QFormLayout(self.settings_group)
        settings_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        settings_layout.setContentsMargins(8, 8, 8, 8)
        settings_layout.setSpacing(8)

        self.mode_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.mode_combo)
        self.mode_label = settings_layout.labelForField(self.mode_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        settings_layout.addRow(QLabel(), self.model_combo)
        self.model_label = settings_layout.labelForField(self.model_combo)

        self.realtime_model_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.realtime_model_combo)
        self.realtime_model_label = settings_layout.labelForField(
            self.realtime_model_combo
        )

        self.language_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.language_combo)
        self.language_label = settings_layout.labelForField(self.language_combo)

        self.realtime_delay_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.realtime_delay_combo)
        self.realtime_delay_label = settings_layout.labelForField(
            self.realtime_delay_combo
        )

        self.realtime_languages_edit = QLineEdit()
        self.realtime_languages_edit.setClearButtonEnabled(True)
        settings_layout.addRow(QLabel(), self.realtime_languages_edit)
        self.realtime_languages_label = settings_layout.labelForField(
            self.realtime_languages_edit
        )

        self.realtime_prompt_edit = QLineEdit()
        self.realtime_prompt_edit.setClearButtonEnabled(True)
        settings_layout.addRow(QLabel(), self.realtime_prompt_edit)
        self.realtime_prompt_label = settings_layout.labelForField(
            self.realtime_prompt_edit
        )

        self.realtime_keywords_edit = QLineEdit()
        self.realtime_keywords_edit.setClearButtonEnabled(True)
        settings_layout.addRow(QLabel(), self.realtime_keywords_edit)
        self.realtime_keywords_label = settings_layout.labelForField(
            self.realtime_keywords_edit
        )

        self.realtime_final_review_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.realtime_final_review_combo)
        self.realtime_final_review_label = settings_layout.labelForField(
            self.realtime_final_review_combo
        )

        self.realtime_final_model_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.realtime_final_model_combo)
        self.realtime_final_model_label = settings_layout.labelForField(
            self.realtime_final_model_combo
        )

        add_recording_limit_row(self, settings_layout)

        content_layout.addWidget(self.auth_group)
        content_layout.addWidget(self.provider_group)
        content_layout.addWidget(self.settings_group)
        content_layout.addStretch()
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

        self._populate_options()
        self.retranslate_ui()
        self._connect_signals()
        self._update_key_source_status()

    def _create_key_visibility_button(self, key_edit: QLineEdit) -> QToolButton:
        button = QToolButton(self)
        button.setCheckable(True)
        button.setFixedWidth(88)
        button.toggled.connect(
            lambda visible, edit=key_edit, control=button: self._set_key_visible(
                edit, control, visible
            )
        )
        self._update_key_visibility_button(button)
        return button

    def _set_key_visible(
        self, key_edit: QLineEdit, button: QToolButton, visible: bool
    ) -> None:
        key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._update_key_visibility_button(button)

    def _update_key_visibility_button(self, button: QToolButton) -> None:
        visible = button.isChecked()
        button.setText(self.tr("Скрыть") if visible else self.tr("Показать"))
        button.setToolTip(
            self.tr("Скрыть API-ключ")
            if visible
            else self.tr("Показать API-ключ")
        )
        button.setAccessibleName(button.toolTip())

    def _populate_options(self):
        self.mode_combo.clear()
        self.mode_combo.addItem(self.tr("Обычное распознавание"), "batch")
        self.mode_combo.addItem(self.tr("Потоковое распознавание"), "streaming")

        self.realtime_model_combo.clear()
        for model_id in OPENAI_REALTIME_TRANSCRIPTION_MODELS:
            self.realtime_model_combo.addItem(model_id, model_id)

        self.language_combo.clear()
        self.language_combo.addItem(self.tr("Авто"), "auto")
        self.language_combo.addItem(self.tr("Русский"), "ru")
        self.language_combo.addItem(self.tr("Английский"), "en")
        self.language_combo.addItem(self.tr("Немецкий"), "de")
        self.language_combo.addItem(self.tr("Французский"), "fr")
        self.language_combo.addItem(self.tr("Испанский"), "es")

        self.realtime_delay_combo.clear()
        for value in ("minimal", "low", "medium", "high", "xhigh"):
            self.realtime_delay_combo.addItem(value, value)

        self.realtime_final_review_combo.clear()
        self.realtime_final_review_combo.addItem(self.tr("Выключена"), "off")
        self.realtime_final_review_combo.addItem(
            self.tr("При подозрительном результате"), "suspicious"
        )
        self.realtime_final_review_combo.addItem(
            self.tr("После каждой записи"), "always"
        )

        self.realtime_final_model_combo.clear()
        for model_id in OPENAI_FINAL_REVIEW_MODELS:
            self.realtime_final_model_combo.addItem(model_id, model_id)
        self._set_models_unavailable(
            self.tr("Speech model access has not been checked for this key.")
        )

    def _connect_signals(self):
        self.use_separate_key_checkbox.toggled.connect(self._on_key_mode_toggled)
        self.voice_key_edit.textChanged.connect(self._on_voice_key_changed)
        self.provider_key_edit.textChanged.connect(self._on_provider_settings_changed)
        self.custom_provider_edit.textChanged.connect(self._on_provider_settings_changed)
        self.api_base_edit.textChanged.connect(self._on_provider_settings_changed)
        self.api_version_edit.textChanged.connect(self._on_provider_settings_changed)
        self.max_retries_spin.valueChanged.connect(self._on_provider_settings_changed)
        self.check_access_button.clicked.connect(self._check_access)
        self.copy_request_example_button.clicked.connect(self._copy_request_example)
        self.model_combo.currentTextChanged.connect(self._on_model_changed)
        self.mode_combo.currentIndexChanged.connect(
            lambda _index: self._update_openai_controls_state()
        )
        self.realtime_model_combo.currentIndexChanged.connect(
            lambda _index: self._update_openai_controls_state()
        )
        self.realtime_delay_combo.currentIndexChanged.connect(
            lambda _index: self._on_provider_settings_changed()
        )
        self.realtime_languages_edit.textChanged.connect(
            self._on_provider_settings_changed
        )
        self.realtime_prompt_edit.textChanged.connect(
            self._on_provider_settings_changed
        )
        self.realtime_keywords_edit.textChanged.connect(
            self._on_provider_settings_changed
        )
        self.realtime_final_review_combo.currentIndexChanged.connect(
            lambda _index: self._update_openai_controls_state()
        )
        self.realtime_final_model_combo.currentIndexChanged.connect(
            lambda _index: self._on_provider_settings_changed()
        )

    def _reset_model_combo(self, preferred_model: str = "auto") -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(self.tr("Авто"), "auto")
        target_model = str(preferred_model or "").strip() or "auto"
        target_index = self.model_combo.findData(target_model)
        if target_index >= 0:
            self.model_combo.setCurrentIndex(target_index)
        elif target_model != "auto":
            self.model_combo.setEditText(target_model)
        else:
            self.model_combo.setCurrentIndex(0)
        self.model_combo.setEnabled(True)
        self.model_combo.blockSignals(False)
        self._update_openai_controls_state()
        self._update_key_source_status()

    def _set_model_combo_status(self, text: str) -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(str(text or "").strip() or " ", "")
        preferred_model = str(self._preferred_model_id or "").strip()
        if preferred_model and preferred_model != "auto":
            self.model_combo.setEditText(preferred_model)
        else:
            self.model_combo.setCurrentIndex(0)
        self.model_combo.setEnabled(True)
        self.model_combo.blockSignals(False)
        self._update_openai_controls_state()

    def _set_models_unavailable(self, text: str) -> None:
        status_text = str(text or "").strip() or self.tr(
            "Speech model list is not loaded yet."
        )
        self._visible_models = []
        self.visible_models_label.setText(status_text)
        preferred_model = (
            str(self._preferred_model_id or "").strip()
            or str(self.model_combo.currentData() or "").strip()
            or "auto"
        )
        self._apply_visible_models((), preferred_model=preferred_model)

    def _mark_models_need_refresh(self, text: str) -> None:
        status_text = str(text or "").strip() or self.tr(
            "Speech model list needs refresh."
        )
        self._visible_models = []
        self.visible_models_label.setText(status_text)
        self._update_openai_controls_state()

    def _load_display_key(self, use_separate_key: bool) -> str:
        if not _SECRETS_AVAILABLE:
            raise SecretBackendError(
                "VOICE_OPENAI_API_KEY",
                "secrets_config is unavailable",
            )

        if use_separate_key:
            return str(get_secret("VOICE_OPENAI_API_KEY", "") or "")

        return resolve_openai_voice_api_key(use_separate_key=False).api_key

    def _load_provider_key(self, model_id: str, custom_llm_provider: str) -> str:
        if not _SECRETS_AVAILABLE:
            raise SecretBackendError(
                "LLM provider API key",
                "secrets_config is unavailable",
            )
        return resolve_litellm_provider_api_key(
            model_id=model_id,
            custom_llm_provider=custom_llm_provider,
        ).api_key

    def _sync_openai_key_display(self) -> None:
        if self.use_separate_key_checkbox.isChecked():
            return
        resolved_key = resolve_openai_voice_api_key(use_separate_key=False).api_key
        if self.voice_key_edit.text() == resolved_key:
            return
        self.voice_key_edit.blockSignals(True)
        self.voice_key_edit.setText(resolved_key)
        self.voice_key_edit.blockSignals(False)

    def _save_provider_key(
        self,
        model_id: str,
        custom_llm_provider: str,
        value: str,
    ) -> None:
        if not _SECRETS_AVAILABLE:
            return
        resolution = resolve_litellm_provider_api_key(
            model_id=model_id,
            custom_llm_provider=custom_llm_provider,
        )
        secret_name = str(resolution.secret_name or "").strip()
        if secret_name:
            normalized_value = str(value or "").strip()
            if not normalized_value:
                logger.warning(
                    "Provider API key field is empty; keeping existing secret %s unchanged.",
                    secret_name,
                )
                return
            if not set_secret(secret_name, normalized_value):
                raise RuntimeError(f"Failed to save provider secret {secret_name}")

    def _save_voice_override_key(self, value: str) -> None:
        if not _SECRETS_AVAILABLE:
            return
        normalized_value = str(value or "").strip()
        if not normalized_value:
            delete_secret("VOICE_OPENAI_API_KEY")
            message = (
                "OpenAI voice key field is empty; deleted VOICE_OPENAI_API_KEY "
                "and refused to keep a stale voice secret."
            )
            logger.error(message)
            raise RuntimeError(message)
        if not set_secret("VOICE_OPENAI_API_KEY", normalized_value):
            raise RuntimeError("Failed to save VOICE_OPENAI_API_KEY")
        saved_value = str(get_secret("VOICE_OPENAI_API_KEY", "") or "").strip()
        if saved_value != normalized_value:
            raise RuntimeError(
                "Saved VOICE_OPENAI_API_KEY does not match the current field value: "
                f"field_fingerprint={_api_key_fingerprint(normalized_value)}, "
                f"saved_fingerprint={_api_key_fingerprint(saved_value)}"
            )

    def _normalize_visible_models(self, models: object) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        items = models if isinstance(models, (list, tuple, set)) else []
        for item in items:
            model_id = str(item or "").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            normalized.append(model_id)
        return normalized

    def _apply_visible_models(
        self,
        models: object,
        preferred_model: str = "",
    ) -> None:
        visible_models = self._normalize_visible_models(models)
        selectable_models = self._normalize_visible_models(
            (*OPENAI_BATCH_MODEL_CATALOG, *visible_models)
        )
        target_model = (
            str(preferred_model or self.model_combo.currentData() or "").strip()
            or self._preferred_model_id
            or "auto"
        )

        self._visible_models = list(visible_models)
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(self.tr("Авто"), "auto")
        for model_id in selectable_models:
            self.model_combo.addItem(model_id, model_id)
        if target_model != "auto" and target_model not in selectable_models:
            self.model_combo.addItem(target_model, target_model)

        target_index = self.model_combo.findData(target_model)
        if target_index < 0:
            target_index = 0
        self.model_combo.setCurrentIndex(target_index)
        self._preferred_model_id = (
            str(self.model_combo.currentData() or "").strip() or "auto"
        )
        self.model_combo.setEnabled(True)
        self.model_combo.blockSignals(False)
        self._update_openai_controls_state()
        self._update_key_source_status()

    def _current_model_value(self) -> str:
        current_index = self.model_combo.currentIndex()
        current_data = str(self.model_combo.currentData() or "").strip()
        current_text = str(self.model_combo.currentText() or "").strip()
        current_item_text = (
            str(self.model_combo.itemText(current_index) or "").strip()
            if current_index >= 0
            else ""
        )
        if current_text and current_text != current_item_text:
            return current_text
        if current_data:
            return current_data
        return str(self._preferred_model_id or "").strip() or "auto"

    def _current_model_uses_openai(self) -> bool:
        return is_openai_transcription_model(self._current_model_value())

    def _uses_openai_runtime(self) -> bool:
        return (
            str(self.mode_combo.currentData() or "") == "streaming"
            or self._current_model_uses_openai()
        )

    def _current_provider_id(self) -> str:
        if str(self.mode_combo.currentData() or "") == "streaming":
            return "openai"
        return get_litellm_provider_id(
            self._current_model_value(),
            custom_llm_provider=self.custom_provider_edit.text().strip(),
        )

    def _current_provider_preset(self):
        return get_litellm_provider_preset(self._current_provider_id())

    def _apply_provider_preset(self) -> None:
        preset = self._current_provider_preset()
        if preset is None:
            self.model_combo.setPlaceholderText("openai/whisper-1")
            self.api_base_edit.setPlaceholderText("https://api.example/v1")
            self.provider_env_value.setText(
                self.tr("Неизвестно, задайте provider_api_key вручную при необходимости.")
            )
            return

        model_placeholder = get_litellm_model_placeholder(preset.provider_id)
        if model_placeholder:
            self.model_combo.setPlaceholderText(model_placeholder)

        api_base_placeholder = (
            str(preset.api_base_placeholder or "").strip()
            or str(preset.default_api_base or "").strip()
            or "https://api.example/v1"
        )
        self.api_base_edit.setPlaceholderText(api_base_placeholder)
        self.provider_env_value.setText(
            format_expected_env_names(preset.provider_id)
            or self.tr("Нет рекомендуемых имен env.")
        )

        current_custom_provider = self.custom_provider_edit.text().strip().lower()
        if (
            (not current_custom_provider or current_custom_provider == "openai")
            and preset.default_custom_llm_provider
            and preset.provider_id != "openai"
        ):
            self.custom_provider_edit.blockSignals(True)
            self.custom_provider_edit.setText(preset.default_custom_llm_provider)
            self.custom_provider_edit.blockSignals(False)

        current_api_base = self.api_base_edit.text().strip()
        if (
            preset.default_api_base
            and (
                not current_api_base
                or current_api_base == "https://api.openai.com/v1"
            )
        ):
            self.api_base_edit.blockSignals(True)
            self.api_base_edit.setText(preset.default_api_base)
            self.api_base_edit.blockSignals(False)

    def _update_effective_config(self) -> None:
        provider_id = self._current_provider_id()
        if not provider_id:
            self.effective_config_value.setText(self.tr("Конфигурация появится после выбора поставщика распознавания речи."))
            return
        resolution = resolve_litellm_provider_api_key(
            model_id=self._current_model_value(),
            custom_llm_provider=self.custom_provider_edit.text().strip(),
            override_key=self.provider_key_edit.text().strip(),
        )
        effective_api_base = self.api_base_edit.text().strip() or self.api_base_edit.placeholderText().strip()
        runtime_model = (
            str(self.realtime_model_combo.currentData() or "").strip()
            if str(self.mode_combo.currentData() or "") == "streaming"
            else self._current_model_value()
        )
        self.effective_config_value.setText(
            self.tr(
                "Поставщик распознавания речи: {provider}\nМодель распознавания речи: {model}\nИсточник ключа: {source}\nAPI base: {api_base}\nПовторы: {retries}"
            ).format(
                provider=provider_id,
                source=resolution.source,
                model=runtime_model or self.model_combo.placeholderText(),
                api_base=effective_api_base or self.tr("не задан"),
                retries=self.max_retries_spin.value(),
            )
        )

    def _update_openai_controls_state(self) -> None:
        streaming = str(self.mode_combo.currentData() or "") == "streaming"
        uses_openai = self._uses_openai_runtime()
        self.model_combo.setVisible(not streaming)
        self.model_label.setVisible(not streaming)
        self.language_combo.setVisible(not streaming)
        self.language_label.setVisible(not streaming)
        self.realtime_model_combo.setVisible(streaming)
        self.realtime_model_label.setVisible(streaming)
        delay_supported = (
            streaming
            and str(self.realtime_model_combo.currentData() or "")
            == OPENAI_REALTIME_TRANSCRIPTION_MODEL
        )
        self.realtime_delay_combo.setVisible(delay_supported)
        self.realtime_delay_label.setVisible(delay_supported)
        for control, label in (
            (self.realtime_languages_edit, self.realtime_languages_label),
            (self.realtime_prompt_edit, self.realtime_prompt_label),
            (self.realtime_keywords_edit, self.realtime_keywords_label),
            (
                self.realtime_final_review_combo,
                self.realtime_final_review_label,
            ),
        ):
            control.setVisible(streaming)
            label.setVisible(streaming)
        final_review_enabled = (
            streaming
            and str(self.realtime_final_review_combo.currentData() or "off")
            != "off"
        )
        self.realtime_final_model_combo.setVisible(final_review_enabled)
        self.realtime_final_model_label.setVisible(final_review_enabled)
        self.provider_group.setVisible(not uses_openai and not streaming)
        self.use_separate_key_checkbox.setEnabled(uses_openai)
        voice_key_enabled = uses_openai and self.use_separate_key_checkbox.isChecked()
        self.voice_key_edit.setEnabled(voice_key_enabled)
        self.voice_key_visibility_button.setEnabled(voice_key_enabled)
        if not voice_key_enabled:
            self.voice_key_visibility_button.setChecked(False)
        if uses_openai:
            self.provider_key_visibility_button.setChecked(False)
        self.check_access_button.setEnabled(
            bool(
                self.realtime_model_combo.currentData()
                if streaming
                else self._current_model_value()
            )
            and not bool(self._check_worker is not None and self._check_worker.isRunning())
        )
        self.copy_request_example_button.setEnabled(
            not streaming and bool(self._current_model_value())
        )
        preset = self._current_provider_preset()
        self.provider_name_value.setText(
            preset.display_name if preset else (self._current_provider_id() or self.tr("custom"))
        )
        self.available_models_title.setText(
            self.tr("OpenAI speech-модели:")
            if uses_openai
            else self.tr("Статус проверки подключения:")
        )
        self._apply_provider_preset()
        self._update_effective_config()

    def _set_refresh_in_progress(self, in_progress: bool) -> None:
        self.check_access_button.setText(
            self.tr("Проверка...")
            if in_progress
            else self.tr("Проверить")
        )
        self._update_openai_controls_state()

    def refresh_on_open(self) -> None:
        # Network access is explicit via the check button. Opening settings
        # must remain instant and must not create a cloud request.
        self._update_openai_controls_state()

    def _refresh_models_from_server(self, *, show_feedback: bool) -> None:
        if not self._uses_openai_runtime():
            self._start_litellm_connection_probe(show_feedback=show_feedback)
            return
        self._sync_openai_key_display()
        if (
            self.use_separate_key_checkbox.isChecked()
            and not self.voice_key_edit.text().strip()
        ):
            self._refresh_request_key = ""
            self._show_feedback_after_refresh = False
            self._set_refresh_in_progress(False)
            message = self.tr(
                "Отдельный Voice OpenAI key включен, но поле ключа пустое."
            )
            self._set_models_unavailable(message)
            if show_feedback:
                notifications.warning(
                    self,
                    self.tr("OpenAI Speech"),
                    self.tr(
                        "Введите актуальный voice key или отключите отдельный ключ, чтобы использовать OpenAI-подключение из настроек LLM."
                    ),
                )
            return
        resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            override_key=self.voice_key_edit.text().strip(),
        )
        self._update_key_source_status()

        if not resolution.api_key:
            self._refresh_request_key = ""
            self._show_feedback_after_refresh = False
            self._set_refresh_in_progress(False)
            self._set_models_unavailable(
                self.tr("Сначала укажите OpenAI API key.")
            )
            if show_feedback:
                notifications.warning(
                    self,
                    self.tr("OpenAI Speech"),
                    self.tr(
                        "Не найден OpenAI API key. Введите voice key или сохраните OpenAI-подключение в настройках LLM."
                    ),
                )
            return

        if self._check_worker is not None and self._check_worker.isRunning():
            return

        self._refresh_request_key = resolution.api_key
        self._show_feedback_after_refresh = bool(show_feedback)
        self._set_refresh_in_progress(True)
        self._set_models_unavailable(self.tr("Loading speech model list..."))
        self.visible_models_label.setText(self.tr("Загружаем список моделей..."))

        worker = _OpenAISpeechCheckWorker(
            self.use_separate_key_checkbox.isChecked(),
            self.voice_key_edit.text().strip(),
            self,
        )
        worker.check_finished.connect(self._on_access_checked)
        worker.finished.connect(worker.deleteLater)
        self._check_worker = worker
        worker.start()

    def _start_litellm_connection_probe(self, *, show_feedback: bool) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        self._show_feedback_after_refresh = bool(show_feedback)
        self._set_refresh_in_progress(True)
        self.visible_models_label.setText(self.tr("Проверяем подключение LiteLLM..."))
        worker = _LiteLLMSpeechCheckWorker(
            model_id=self._current_model_value(),
            custom_llm_provider=self.custom_provider_edit.text().strip(),
            provider_api_key=self.provider_key_edit.text().strip(),
            api_base=self.api_base_edit.text().strip(),
            api_version=self.api_version_edit.text().strip(),
            language=str(self.language_combo.currentData() or "auto"),
            max_retries=self.max_retries_spin.value(),
            parent=self,
        )
        worker.check_finished.connect(self._on_litellm_access_checked)
        worker.finished.connect(worker.deleteLater)
        self._check_worker = worker
        worker.start()

    def retranslate_ui(self):
        self.auth_group.setTitle(self.tr("OpenAI Speech"))
        self.provider_group.setTitle(self.tr("Настройки поставщика LiteLLM"))
        self.settings_group.setTitle(self.tr("Параметры распознавания"))
        self.setup_hint_label.setText(
            self.tr(
                "Для OpenAI-моделей используйте профиль подключения OpenAI из раздела «Подключения к моделям» или отдельный ключ распознавания. "
                "Для других поставщиков LiteLLM можно вручную ввести ID модели, а ключи и endpoint берутся из их env/config."
            )
        )
        self.provider_hint_label.setText(
            self.tr(
                "Эти поля используются для поставщиков распознавания речи LiteLLM, кроме OpenAI. "
                "Ключ поставщика хранится в хранилище секретов и передаётся среде выполнения распознавания."
            )
        )
        self.use_separate_key_checkbox.setText(
            self.tr("Использовать отдельный OpenAI key только для voice_control")
        )
        self.voice_key_label.setText(self.tr("Voice OpenAI API key:"))
        self.voice_key_edit.setPlaceholderText("sk-...")
        self.key_source_label.setText(self.tr("Источник ключа:"))
        self.available_models_title.setText(self.tr("Видимые OpenAI speech-модели:"))
        self.provider_name_label.setText(self.tr("Provider:"))
        self.provider_env_label.setText(self.tr("Ожидаемые env:"))
        self.custom_provider_label.setText(self.tr("custom_llm_provider:"))
        self.provider_key_label.setText(self.tr("Provider API key:"))
        self.api_base_label.setText(self.tr("API base:"))
        self.api_version_label.setText(self.tr("API version:"))
        self.max_retries_label.setText(self.tr("Max retries:"))
        self.effective_config_label.setText(self.tr("Эффективная конфигурация:"))
        set_compact_icon(self.copy_request_example_button, self.tr("Скопировать curl/payload"), glyph='copy')
        self.provider_key_edit.setPlaceholderText(self.tr("Provider secret override"))
        self._update_key_visibility_button(self.voice_key_visibility_button)
        self._update_key_visibility_button(self.provider_key_visibility_button)
        self.api_version_edit.setPlaceholderText(self.tr("Optional API version"))
        if self.model_label:
            self.model_label.setText(self.tr("Модель файла:"))
        if self.realtime_model_label:
            self.realtime_model_label.setText(
                self.tr("Потоковая модель:")
            )
        if self.mode_label:
            self.mode_label.setText(self.tr("Режим:"))
        if self.language_label:
            self.language_label.setText(self.tr("Язык (подсказка):"))
        if self.realtime_delay_label:
            self.realtime_delay_label.setText(
                self.tr("Задержка Realtime:")
            )
        self.realtime_languages_label.setText(
            self.tr("Ожидаемые языки:")
        )
        self.realtime_prompt_label.setText(
            self.tr("Контекст записи:")
        )
        self.realtime_keywords_label.setText(
            self.tr("Ключевые термины:")
        )
        self.realtime_final_review_label.setText(
            self.tr("Финальная перепроверка:")
        )
        self.realtime_final_model_label.setText(
            self.tr("Модель перепроверки:")
        )
        self.language_combo.setToolTip(
            self.tr("Необязательная подсказка для OpenAI. Значение 'Авто' не отправляет language hint.")
        )
        self.realtime_languages_edit.setPlaceholderText("ru, en")
        self.realtime_languages_edit.setToolTip(
            self.tr(
                "Коды ожидаемых языков через запятую. Пустое поле включает автоопределение."
            )
        )
        self.realtime_prompt_edit.setPlaceholderText(
            self.tr("Например: диктовка заметки о программном интерфейсе")
        )
        self.realtime_prompt_edit.setToolTip(
            self.tr(
                "Описание темы или обстановки записи; не повторяйте инструкцию распознавания."
            )
        )
        self.realtime_keywords_edit.setPlaceholderText(
            self.tr("Screph, OpenAI, названия и термины")
        )
        self.realtime_keywords_edit.setToolTip(
            self.tr(
                "Точные слова и фразы через запятую. Символы < и > недопустимы."
            )
        )
        self.realtime_final_review_combo.setToolTip(
            self.tr(
                "Повторно распознаёт сохранённое аудио после завершения потока. "
                "Режим «подозрительный» срабатывает при пустом тексте или неожиданном смешении письменностей."
            )
        )
        retranslate_recording_limit_row(self)
        self._set_refresh_in_progress(
            bool(self._check_worker is not None and self._check_worker.isRunning())
        )
        self._update_key_source_status()
        self._apply_provider_preset()
        self._update_effective_config()

    def _on_key_mode_toggled(self, checked: bool):
        del checked
        self._update_openai_controls_state()
        self._update_key_source_status()
        self._set_models_unavailable(self.tr("Speech model list needs refresh."))

    def _on_voice_key_changed(self):
        self._update_key_source_status()
        self._mark_models_need_refresh(self.tr("Speech model list needs refresh."))

    def _on_provider_settings_changed(self):
        self._update_key_source_status()
        self._apply_provider_preset()
        self._update_effective_config()

    def _on_model_changed(self):
        self._preferred_model_id = self._current_model_value()
        self._update_openai_controls_state()
        self._update_key_source_status()
        self._apply_provider_preset()
        self._update_effective_config()

    def _update_key_source_status(self):
        if not self._current_model_uses_openai():
            resolution = resolve_litellm_provider_api_key(
                model_id=self._current_model_value(),
                custom_llm_provider=self.custom_provider_edit.text().strip(),
                override_key=self.provider_key_edit.text().strip(),
            )
            provider_label = resolution.provider_id or self.tr("custom")
            if resolution.source == "provider_override":
                text = self.tr(
                    "Будет использоваться отдельный provider_api_key для {provider}."
                ).format(provider=provider_label)
            elif resolution.source == "provider_secret":
                text = self.tr(
                    "Будет использоваться secret {secret_name} для {provider}."
                ).format(
                    secret_name=resolution.secret_name,
                    provider=provider_label,
                )
            elif resolution.source == "provider_env":
                text = self.tr(
                    "Будет использоваться env/config secret {secret_name} для {provider}."
                ).format(
                    secret_name=resolution.secret_name,
                    provider=provider_label,
                )
            else:
                text = self.tr(
                    "Для поставщика LiteLLM {provider} не найден API-ключ. Если поставщик требует ключ, задайте его явно."
                ).format(provider=provider_label)
            self.key_source_status_label.setText(
                text
            )
            return
        self._sync_openai_key_display()
        if (
            self.use_separate_key_checkbox.isChecked()
            and not self.voice_key_edit.text().strip()
        ):
            self.key_source_status_label.setText(
                self.tr(
                    "Отдельный voice key включен, но поле пустое. Старый VOICE_OPENAI_API_KEY не будет использоваться при сохранении."
                )
            )
            return
        resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            override_key=self.voice_key_edit.text().strip(),
        )
        if resolution.source == "voice_override":
            text = self.tr("Будет использоваться отдельный voice key.")
        elif resolution.source == "llm_openai_profile":
            text = self.tr(
                "Будет использоваться профиль подключения OpenAI из раздела «Подключения к моделям»."
            )
        else:
            if self.use_separate_key_checkbox.isChecked():
                text = self.tr(
                    "Ключ распознавания не задан. Профиль подключения OpenAI тоже не найден."
                )
            else:
                text = self.tr("Профиль подключения OpenAI не найден.")
        self.key_source_status_label.setText(text)

    def is_valid(self, *, show_message: bool = True) -> bool:
        if str(self.mode_combo.currentData() or "") == "streaming":
            invalid_keywords = [
                keyword
                for keyword in normalize_openai_hint_values(
                    self.realtime_keywords_edit.text()
                )
                if any(character in keyword for character in "<>\r\n")
            ]
            if invalid_keywords:
                if show_message:
                    notifications.warning(
                        self,
                        self.tr("OpenAI Realtime"),
                        self.tr(
                            "Ключевые термины не должны содержать <, > или переносы строк."
                        ),
                    )
                return False
            resolution = resolve_openai_voice_api_key(
                use_separate_key=self.use_separate_key_checkbox.isChecked(),
                override_key=self.voice_key_edit.text().strip(),
            )
            if resolution.api_key:
                return True
            if show_message:
                notifications.warning(
                    self,
                    self.tr("OpenAI Realtime"),
                    self.tr(
                        "Для потокового режима требуется OpenAI API key."
                    ),
                )
            return False
        if not self._current_model_uses_openai():
            resolution = resolve_litellm_provider_api_key(
                model_id=self._current_model_value(),
                custom_llm_provider=self.custom_provider_edit.text().strip(),
                override_key=self.provider_key_edit.text().strip(),
            )
            validation = validate_litellm_provider_settings(
                model_id=self._current_model_value(),
                custom_llm_provider=self.custom_provider_edit.text().strip(),
                api_base=self.api_base_edit.text().strip(),
                api_version=self.api_version_edit.text().strip(),
                provider_api_key=self.provider_key_edit.text().strip(),
                has_resolved_provider_key=bool(resolution.api_key),
            )
            if validation.is_valid:
                return True
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Поставщик распознавания речи LiteLLM"),
                    "\n".join(validation.errors),
                )
            return False
        if self.use_separate_key_checkbox.isChecked():
            voice_key = self.voice_key_edit.text().strip()
            if not voice_key:
                if show_message:
                    notifications.warning(
                        self,
                        self.tr("OpenAI Speech"),
                        self.tr(
                            "Включен отдельный Voice OpenAI key, но поле ключа пустое. "
                            "Введите актуальный ключ распознавания или отключите отдельный ключ, чтобы использовать профиль OpenAI из раздела «Подключения к моделям»."
                        ),
                    )
                return False
            resolution = resolve_openai_voice_api_key(
                use_separate_key=True,
                override_key=voice_key,
            )
        else:
            resolution = resolve_openai_voice_api_key(use_separate_key=False)
        if resolution.api_key:
            return True

        if show_message:
            notifications.warning(
                self,
                self.tr("OpenAI Speech"),
                self.tr(
                    "Не найден OpenAI API key. Введите voice key или сохраните OpenAI-подключение в настройках LLM."
                ),
            )
        return False

    def save_specific_settings(self, settings_manager: Any) -> None:
        view_model = self._current_view_model()
        self._preferred_model_id = view_model.model
        provider_key_resolution = resolve_litellm_provider_api_key(
            model_id=view_model.model,
            custom_llm_provider=view_model.custom_llm_provider,
            override_key=view_model.provider_api_key,
        )
        view_model.persist(
            settings_manager,
            save_override_key=self._save_voice_override_key
            if _SECRETS_AVAILABLE
            else None,
            save_provider_key=(
                self._save_provider_key if _SECRETS_AVAILABLE else None
            ),
            has_resolved_provider_key=bool(provider_key_resolution.api_key),
        )

    def load_specific_settings(self, settings_manager: Any) -> None:
        self.setEnabled(True)
        try:
            view_model = OpenAIRecognizerSettingsViewModel.load(
                settings_manager,
                load_display_key=self._load_display_key,
                load_provider_key=self._load_provider_key,
            )
        except SecretBackendError:
            logger.exception("Failed to read the OpenAI Speech secrets")
            self.setEnabled(False)
            notifications.critical(
                self,
                self.tr("Хранилище секретов недоступно"),
                self.tr(
                    "Настройки OpenAI Speech заблокированы: не удалось прочитать "
                    "системное хранилище секретов. Подробности записаны в журнал."
                ),
            )
            return

        self.use_separate_key_checkbox.setChecked(view_model.use_separate_key)
        self.voice_key_edit.setText(view_model.voice_api_key_override)
        self.provider_key_edit.setText(view_model.provider_api_key)
        self.api_base_edit.setText(view_model.api_base)
        self.api_version_edit.setText(view_model.api_version)
        self.custom_provider_edit.setText(view_model.custom_llm_provider)
        self.max_retries_spin.setValue(view_model.max_retries)
        mode_index = self.mode_combo.findData(view_model.mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)
        delay_index = self.realtime_delay_combo.findData(
            view_model.realtime_delay
        )
        if delay_index >= 0:
            self.realtime_delay_combo.setCurrentIndex(delay_index)
        realtime_model_index = self.realtime_model_combo.findData(
            view_model.realtime_model
        )
        if realtime_model_index < 0:
            realtime_model_index = self.realtime_model_combo.findData(
                OPENAI_REALTIME_TRANSCRIPTION_MODEL
            )
        if realtime_model_index >= 0:
            self.realtime_model_combo.setCurrentIndex(realtime_model_index)
        self.realtime_languages_edit.setText(
            ", ".join(view_model.realtime_languages)
        )
        self.realtime_prompt_edit.setText(view_model.realtime_prompt)
        self.realtime_keywords_edit.setText(
            ", ".join(view_model.realtime_keywords)
        )
        final_review_index = self.realtime_final_review_combo.findData(
            view_model.realtime_final_review
        )
        if final_review_index >= 0:
            self.realtime_final_review_combo.setCurrentIndex(
                final_review_index
            )
        final_model_index = self.realtime_final_model_combo.findData(
            view_model.realtime_final_model
        )
        if final_model_index >= 0:
            self.realtime_final_model_combo.setCurrentIndex(final_model_index)
        self._preferred_model_id = view_model.model or "auto"

        language_index = self.language_combo.findData(view_model.language)
        if language_index >= 0:
            self.language_combo.setCurrentIndex(language_index)

        self.recording_max_duration_spin.setValue(view_model.max_duration)
        self._on_key_mode_toggled(view_model.use_separate_key)
        self._update_openai_controls_state()

    def get_settings(self) -> dict:
        return self._current_view_model().to_runtime_settings_dict()

    def _current_view_model(self) -> OpenAIRecognizerSettingsViewModel:
        return OpenAIRecognizerSettingsViewModel(
            model=self._current_model_value(),
            mode=str(self.mode_combo.currentData() or "batch"),
            realtime_model=str(
                self.realtime_model_combo.currentData()
                or OPENAI_REALTIME_TRANSCRIPTION_MODEL
            ),
            realtime_delay=str(
                self.realtime_delay_combo.currentData() or "high"
            ),
            realtime_languages=normalize_openai_hint_values(
                self.realtime_languages_edit.text()
            ),
            realtime_prompt=self.realtime_prompt_edit.text().strip(),
            realtime_keywords=normalize_openai_hint_values(
                self.realtime_keywords_edit.text()
            ),
            realtime_final_review=str(
                self.realtime_final_review_combo.currentData()
                or "suspicious"
            ),
            realtime_final_model=str(
                self.realtime_final_model_combo.currentData()
                or "gpt-transcribe"
            ),
            language=str(self.language_combo.currentData() or "auto"),
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            voice_api_key_override=self.voice_key_edit.text().strip(),
            provider_api_key=self.provider_key_edit.text().strip(),
            api_base=self.api_base_edit.text().strip(),
            api_version=self.api_version_edit.text().strip(),
            custom_llm_provider=self.custom_provider_edit.text().strip(),
            max_retries=self.max_retries_spin.value(),
            max_duration=self.recording_max_duration_spin.value(),
        )

    def _check_access(self):
        self._refresh_models_from_server(show_feedback=True)

    def _copy_request_example(self) -> None:
        model_id = self._current_model_value()
        if not model_id:
            notifications.warning(
                self,
                self.tr("Отладка подключения"),
                self.tr("Сначала выберите или введите model id."),
            )
            return

        example = build_litellm_transcription_debug_example(
            model_id=model_id,
            custom_llm_provider=self.custom_provider_edit.text().strip(),
            provider_api_key=self.provider_key_edit.text().strip(),
            api_base=self.api_base_edit.text().strip(),
            api_version=self.api_version_edit.text().strip(),
            language=str(self.language_combo.currentData() or "auto"),
            max_retries=self.max_retries_spin.value(),
        )
        QApplication.clipboard().setText(example)
        notifications.information(
            self,
            self.tr("Отладка подключения"),
            self.tr("Пример curl/payload скопирован в буфер обмена."),
        )

    def _on_access_checked(
        self, is_ok: bool, message: str, models: object, source: str
    ) -> None:
        del source

        current_resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            override_key=self.voice_key_edit.text().strip(),
        )
        show_feedback = self._show_feedback_after_refresh
        self._show_feedback_after_refresh = False
        self._check_worker = None
        self._set_refresh_in_progress(False)

        if self._refresh_request_key and (
            str(current_resolution.api_key or "").strip()
            != str(self._refresh_request_key or "").strip()
        ):
            self._refresh_request_key = ""
            self._update_key_source_status()
            self._set_models_unavailable(self.tr("Speech model list needs refresh."))
            return

        self._refresh_request_key = ""

        visible_models = self._normalize_visible_models(models)
        no_visible_models = not bool(visible_models)
        if visible_models:
            preferred_model = (
                str(self.model_combo.currentData() or "").strip()
                or self._preferred_model_id
                or "auto"
            )
            self._apply_visible_models(visible_models, preferred_model=preferred_model)
            self.visible_models_label.setText(
                self.tr(
                    "Подтверждены для текущего ключа: {models}. "
                    "Полный поддерживаемый каталог доступен в списке моделей."
                ).format(models=", ".join(visible_models))
            )
        else:
            self.visible_models_label.setText(message or self.tr("не найдены"))

        if no_visible_models:
            self._set_models_unavailable(
                message or self.tr("Speech models are not available.")
            )
        self._update_key_source_status()

        if show_feedback:
            title = self.tr("Проверка подключения")
            if is_ok:
                notifications.information(self, title, message)
            else:
                notifications.warning(self, title, message)

    def _on_litellm_access_checked(
        self,
        is_ok: bool,
        message: str,
        status: str,
        provider_id: str,
        key_source: str,
    ) -> None:
        del provider_id, key_source

        show_feedback = self._show_feedback_after_refresh
        self._show_feedback_after_refresh = False
        self._check_worker = None
        self._set_refresh_in_progress(False)
        status_label = str(status or "unknown").strip() or "unknown"
        summary = self.tr("Статус: {status}\n{message}").format(
            status=status_label,
            message=message or self.tr("Нет ответа от поставщика распознавания речи."),
        )
        self.visible_models_label.setText(summary)
        self._update_key_source_status()
        if show_feedback:
            title = self.tr("Проверка LiteLLM")
            if is_ok:
                notifications.information(self, title, summary)
            else:
                notifications.warning(self, title, summary)
