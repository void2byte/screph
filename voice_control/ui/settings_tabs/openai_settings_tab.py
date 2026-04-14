"""Settings tab for OpenAI Speech / Whisper voice recognition."""

from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from settings_modules.settings_manager import SettingsManager
from voice_control.ui.settings_tabs.recording_limit import (
    add_recording_limit_row,
    load_recording_limit,
    retranslate_recording_limit_row,
    save_recording_limit,
)
from voice_control.utils.openai_speech import (
    list_visible_openai_speech_models,
    resolve_openai_voice_api_key,
)

try:
    from gui.api_key_helper import attach_provider_key_assistant
except ImportError:

    def attach_provider_key_assistant(*args, **kwargs):
        return None, None

try:
    from secrets_config import get_secret, set_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

    def get_secret(key: str, default: str = "") -> str:
        return default

    def set_secret(key: str, value: str) -> bool:
        return False


logger = logging.getLogger(__name__)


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
            else "shared OPENAI_API_KEY"
        )
        message = (
            f"OpenAI Speech is available via {source_label}. "
            f"Visible models: {', '.join(models)}"
        )
        self.check_finished.emit(True, message, models, resolution.source)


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

        self.auth_group = QGroupBox()
        auth_layout = QFormLayout(self.auth_group)

        self.use_separate_key_checkbox = QCheckBox()
        auth_layout.addRow(self.use_separate_key_checkbox)

        self.voice_key_edit = QLineEdit()
        self.voice_key_edit.setEchoMode(QLineEdit.Password)
        voice_key_row = QHBoxLayout()
        voice_key_row.addWidget(self.voice_key_edit)
        attach_provider_key_assistant(voice_key_row, "openai", self)
        self.check_access_button = QPushButton()
        voice_key_row.addWidget(self.check_access_button)
        self.voice_key_label = QLabel()
        auth_layout.addRow(self.voice_key_label, voice_key_row)

        self.key_source_status_label = QLabel()
        self.key_source_status_label.setWordWrap(True)
        self.key_source_label = QLabel()
        auth_layout.addRow(self.key_source_label, self.key_source_status_label)

        self.visible_models_label = QLabel()
        self.visible_models_label.setWordWrap(True)
        self.available_models_title = QLabel()
        auth_layout.addRow(self.available_models_title, self.visible_models_label)

        self.settings_group = QGroupBox()
        settings_layout = QFormLayout(self.settings_group)

        self.model_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.model_combo)
        self.model_label = settings_layout.labelForField(self.model_combo)

        self.language_combo = QComboBox()
        settings_layout.addRow(QLabel(), self.language_combo)
        self.language_label = settings_layout.labelForField(self.language_combo)
        add_recording_limit_row(self, settings_layout)

        layout.addWidget(self.auth_group)
        layout.addWidget(self.settings_group)
        layout.addStretch()

        self._populate_options()
        self.retranslate_ui()
        self._connect_signals()
        self._update_key_source_status()

    def _populate_options(self):
        self._set_models_unavailable(self.tr("Speech model list is not loaded yet."))

        self.language_combo.clear()
        self.language_combo.addItem(self.tr("Авто"), "auto")
        self.language_combo.addItem(self.tr("Русский"), "ru")
        self.language_combo.addItem(self.tr("Английский"), "en")
        self.language_combo.addItem(self.tr("Немецкий"), "de")
        self.language_combo.addItem(self.tr("Французский"), "fr")
        self.language_combo.addItem(self.tr("Испанский"), "es")

    def _connect_signals(self):
        self.use_separate_key_checkbox.toggled.connect(self._on_key_mode_toggled)
        self.voice_key_edit.textChanged.connect(self._on_voice_key_changed)
        self.check_access_button.clicked.connect(self._check_access)

    def _reset_model_combo(self, preferred_model: str = "auto") -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(self.tr("Авто"), "auto")
        self.model_combo.setCurrentIndex(0)
        self.model_combo.setEnabled(True)
        self.model_combo.blockSignals(False)

    def _set_model_combo_status(self, text: str) -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(str(text or "").strip() or " ", "")
        self.model_combo.setCurrentIndex(0)
        self.model_combo.setEnabled(False)
        self.model_combo.blockSignals(False)

    def _set_models_unavailable(self, text: str) -> None:
        status_text = str(text or "").strip() or self.tr(
            "Speech model list is not loaded yet."
        )
        self._visible_models = []
        self.visible_models_label.setText(status_text)
        self._set_model_combo_status(status_text)

    def _load_display_key(self, use_separate_key: bool) -> str:
        if not _SECRETS_AVAILABLE:
            return ""

        if use_separate_key:
            return str(get_secret("VOICE_OPENAI_API_KEY", "") or "")

        return str(get_secret("OPENAI_API_KEY", "") or "")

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
        target_model = (
            str(preferred_model or self.model_combo.currentData() or "").strip()
            or self._preferred_model_id
            or "auto"
        )

        self._visible_models = list(visible_models)
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(self.tr("Авто"), "auto")
        for model_id in visible_models:
            self.model_combo.addItem(model_id, model_id)

        if target_model != "auto" and target_model not in visible_models:
            target_model = "auto"
        target_index = self.model_combo.findData(target_model)
        if target_index < 0:
            target_index = 0
        self.model_combo.setCurrentIndex(target_index)
        self._preferred_model_id = (
            str(self.model_combo.currentData() or "").strip() or "auto"
        )
        self.model_combo.setEnabled(True)
        self.model_combo.blockSignals(False)

    def _current_model_value(self) -> str:
        return (
            str(self.model_combo.currentData() or "").strip()
            or str(self._preferred_model_id or "").strip()
            or "auto"
        )

    def _set_refresh_in_progress(self, in_progress: bool) -> None:
        self.check_access_button.setEnabled(not in_progress)
        self.check_access_button.setText(
            self.tr("Проверка...")
            if in_progress
            else self.tr("Проверить")
        )

    def refresh_on_open(self) -> None:
        self._refresh_models_from_server(show_feedback=False)

    def _refresh_models_from_server(self, *, show_feedback: bool) -> None:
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
                QMessageBox.warning(
                    self,
                    self.tr("OpenAI Speech"),
                    self.tr(
                        "Не найден OpenAI API key. Введите voice key или сохраните общий OPENAI_API_KEY."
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

    def retranslate_ui(self):
        self.auth_group.setTitle(self.tr("OpenAI Speech / Whisper"))
        self.settings_group.setTitle(self.tr("Параметры распознавания"))
        self.use_separate_key_checkbox.setText(
            self.tr("Использовать отдельный OpenAI key только для voice_control")
        )
        self.voice_key_label.setText(self.tr("Voice OpenAI API key:"))
        self.voice_key_edit.setPlaceholderText("sk-...")
        self.key_source_label.setText(self.tr("Источник ключа:"))
        self.available_models_title.setText(self.tr("Видимые speech-модели:"))
        if self.model_label:
            self.model_label.setText(self.tr("Модель:"))
        if self.language_label:
            self.language_label.setText(self.tr("Язык (подсказка):"))
        self.language_combo.setToolTip(
            self.tr("Необязательная подсказка для OpenAI. Значение 'Авто' не отправляет language hint.")
        )
        retranslate_recording_limit_row(self)
        self._set_refresh_in_progress(
            bool(self._check_worker is not None and self._check_worker.isRunning())
        )

    def _on_key_mode_toggled(self, checked: bool):
        self.voice_key_edit.setEnabled(checked)
        self._update_key_source_status()
        self._set_models_unavailable(self.tr("Speech model list needs refresh."))

    def _on_voice_key_changed(self):
        self._update_key_source_status()
        self._set_models_unavailable(self.tr("Speech model list needs refresh."))

    def _update_key_source_status(self):
        resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            override_key=self.voice_key_edit.text().strip(),
        )
        if resolution.source == "voice_override":
            text = self.tr("Будет использоваться отдельный voice key.")
        elif resolution.source == "shared_openai":
            text = self.tr(
                "Будет использоваться общий OPENAI_API_KEY из настроек LLM."
            )
        else:
            if self.use_separate_key_checkbox.isChecked():
                text = self.tr(
                    "Voice key не задан. Общий OPENAI_API_KEY тоже не найден."
                )
            else:
                text = self.tr("Общий OPENAI_API_KEY не найден.")
        self.key_source_status_label.setText(text)

    def is_valid(self) -> bool:
        resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key_checkbox.isChecked(),
            override_key=self.voice_key_edit.text().strip(),
        )
        if resolution.api_key:
            return True

        QMessageBox.warning(
            self,
            self.tr("OpenAI Speech"),
            self.tr(
                "Не найден OpenAI API key. Введите voice key или сохраните общий OPENAI_API_KEY."
            ),
        )
        return False

    def save_specific_settings(self, settings_manager: SettingsManager) -> None:
        use_separate_key = self.use_separate_key_checkbox.isChecked()
        override_key = self.voice_key_edit.text().strip()
        current_model = self._current_model_value()
        self._preferred_model_id = current_model
        if _SECRETS_AVAILABLE and use_separate_key:
            set_secret("VOICE_OPENAI_API_KEY", override_key)

        settings_manager.update_settings(
            {
                "voice_recognition": {
                    "openai": {
                        "model": current_model,
                        "language": self.language_combo.currentData(),
                        "use_separate_key": use_separate_key,
                    }
                }
            }
        )
        save_recording_limit(
            settings_manager,
            "openai",
            self.recording_max_duration_spin.value(),
        )

    def load_specific_settings(self, settings_manager: SettingsManager) -> None:
        settings = settings_manager.get_setting("voice_recognition.openai", {}) or {}
        use_separate_key = bool(settings.get("use_separate_key", False))
        model = str(settings.get("model", "whisper-1") or "whisper-1")
        language = str(settings.get("language", "auto") or "auto")
        voice_key = self._load_display_key(use_separate_key)

        self.use_separate_key_checkbox.setChecked(use_separate_key)
        self.voice_key_edit.setText(voice_key)
        self._preferred_model_id = model or "auto"
        self._set_models_unavailable(self.tr("Speech model list is not loaded yet."))

        language_index = self.language_combo.findData(language)
        if language_index >= 0:
            self.language_combo.setCurrentIndex(language_index)

        self._on_key_mode_toggled(use_separate_key)
        self._set_models_unavailable(self.tr("Speech model list is not loaded yet."))
        load_recording_limit(self, settings_manager, "openai")

    def get_settings(self) -> dict:
        return {
            "model": self._current_model_value(),
            "language": self.language_combo.currentData(),
            "use_separate_key": self.use_separate_key_checkbox.isChecked(),
            "voice_api_key_override": self.voice_key_edit.text().strip(),
        }

    def _check_access(self):
        self._refresh_models_from_server(show_feedback=True)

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
            self.visible_models_label.setText(", ".join(visible_models))
        else:
            self.visible_models_label.setText(message or self.tr("не найдены"))

        if no_visible_models:
            self._set_models_unavailable(
                message or self.tr("Speech models are not available.")
            )
        self._update_key_source_status()

        if show_feedback:
            return
