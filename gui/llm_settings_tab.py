"""
Вкладка настроек LLM для автоподбора параметров CV.

Позволяет:
- Выбрать режим автоподбора (эвристики, LLM, комбинированный)
- Настроить провайдера (OpenAI, Anthropic, локальный)
- Ввести API ключи
- Скачать локальные модели для Ollama
"""

import logging
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QPushButton,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QDialog,
    QLabel,
    QCheckBox,
    QTextEdit,
    QScrollArea,
)
from PySide6.QtCore import Signal, Qt, QEvent, QSignalBlocker

from gui.api_key_helper import attach_provider_key_assistant
from gui.llm_settings import (
    APIKeyValidator,
    DYNAMIC_MODEL_PROVIDERS,
    OLLAMA_VISION_MODELS,
    OllamaChecker,
    OllamaModelPuller,
    PROVIDER_MODELS as GUI_PROVIDER_MODELS,
    ProviderModelsController,
    RefreshOnOpenComboBox,
    get_provider_key_check_options,
    get_litellm_models_cached,
)
from optional_features.codegen import is_codegen_mode_available

# Импорт secrets_config
try:
    from secrets_config import secrets, get_secret, set_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

# Импорт конфигурации LLM
try:
    from vision.auto_tune.config import (
        get_config,
        set_config,
        TuningMode,
        AutoTuneConfig,
    )

    _CONFIG_AVAILABLE = True
except ImportError:
    _CONFIG_AVAILABLE = False

if TYPE_CHECKING:
    from settings_modules.settings_manager import SettingsManager

logger = logging.getLogger(__name__)


_API_KEY_STATUS_STYLES = {
    "success": "color: #2e7d32;",
    "warning": "color: #d19a66;",
    "error": "color: #c62828;",
    "neutral": "color: #888;",
}


class LLMSettingsTab(QWidget):
    """Вкладка настроек LLM для автоподбора параметров CV."""

    # Сигнал для уведомления об изменении настроек (для обновления UI в других компонентах)
    settings_changed = Signal()

    # Доступные vision модели для Ollama

    def __init__(self, parent=None):
        super().__init__(parent)
        self._codegen_enabled = is_codegen_mode_available()
        self._validator_thread = None
        self._ollama_checker_thread = None
        self._model_puller_thread = None
        self._provider_key_mode_combos = {}
        self._provider_key_buttons = {}
        self._provider_key_status_labels = {}
        self._dynamic_model_providers = DYNAMIC_MODEL_PROVIDERS
        self._loading = True  # Флаг для блокировки сигналов при загрузке
        self._init_ui()
        self._load_settings()
        self._loading = False

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area для предотвращения сжатия UI
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # === Группа: Режим работы ===
        self.mode_group = QGroupBox(self.tr("Режим автоподбора"))
        mode_layout = QFormLayout(self.mode_group)
        mode_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.mode_sync_hint_label = QLabel(
            self.tr(
                "Эти настройки CV синхронизированы со вкладкой 'Настройки CV'. "
                "Здесь отдельно управляются AI выбор метода и подбор параметров."
            )
        )
        self.mode_sync_hint_label.setWordWrap(True)
        self.mode_sync_hint_label.setStyleSheet("color: #888;")
        mode_layout.addRow("", self.mode_sync_hint_label)

        self.delegate_algorithm_checkbox = QCheckBox(
            self.tr("AI выбирать метод перед подбором параметров")
        )
        self.delegate_algorithm_checkbox.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящий CV-метод, "
                "а затем подбирает параметры для него."
            )
        )
        self.delegate_algorithm_checkbox.toggled.connect(
            self._on_delegate_algorithm_toggled
        )
        mode_layout.addRow(self.tr("Выбор метода:"), self.delegate_algorithm_checkbox)

        # Упрощённый комбобокс режима (3 варианта)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("📊 " + self.tr("Только эвристики"), "heuristic")
        self.mode_combo.addItem("✨ " + self.tr("Только LLM"), "llm_only")
        self.mode_combo.addItem(
            "📊 + LLM " + self.tr("(комбинированный)"), "llm_assisted"
        )
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        mode_layout.addRow(self.tr("Подбор параметров:"), self.mode_combo)

        # Для совместимости
        self.mode_combo_unified = self.mode_combo

        layout.addWidget(self.mode_group)

        # === Группа: Модель для CV ===
        self.cv_group = QGroupBox(self.tr("Модель для CV (анализ изображений)"))
        cv_layout = QFormLayout(self.cv_group)
        cv_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Провайдер для CV
        self.cv_provider_combo = QComboBox()
        self.cv_provider_combo.addItem("OpenAI", "openai")
        self.cv_provider_combo.addItem("Anthropic", "anthropic")
        self.cv_provider_combo.addItem("Google Gemini", "gemini")
        self.cv_provider_combo.addItem("🦙 Ollama (локально)", "local")
        self.cv_provider_combo.currentIndexChanged.connect(self._on_cv_provider_changed)
        cv_layout.addRow(self.tr("Провайдер:"), self.cv_provider_combo)

        # Модель для CV
        self.cv_model_combo = RefreshOnOpenComboBox()
        self.cv_model_combo.setMinimumWidth(250)
        self.cv_model_combo.currentIndexChanged.connect(self._on_cv_model_selected)
        self.cv_model_combo.set_before_popup_callback(
            lambda: self._provider_models.handle_popup("cv")
        )
        cv_layout.addRow(self.tr("Модель:"), self.cv_model_combo)

        self.cv_model_status_label = QLabel("")
        self.cv_model_status_label.setWordWrap(True)
        self.cv_model_status_label.setStyleSheet("color: #888;")
        cv_layout.addRow("", self.cv_model_status_label)

        self.cv_include_full_context_checkbox = QCheckBox(
            self.tr("Отправлять основное изображение как контекст к ROI")
        )
        self.cv_include_full_context_checkbox.setToolTip(
            self.tr(
                "Когда выбрана область, дополнительно отправлять в LLM полное исходное изображение как контекст сцены."
            )
        )
        self.cv_include_full_context_checkbox.setChecked(False)
        self.cv_include_full_context_checkbox.toggled.connect(
            lambda *_args: self.save_settings() if not self._loading else None
        )
        cv_layout.addRow("", self.cv_include_full_context_checkbox)

        self.model_select_combo = self.cv_model_combo

        layout.addWidget(self.cv_group)

        # === Группа: Модель для Screph Code ===
        self.codegen_group = QGroupBox(
            self.tr("Модель для Screph Code (генерация кода)")
        )
        codegen_layout = QFormLayout(self.codegen_group)
        codegen_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Провайдер для Codegen
        self.codegen_provider_combo = QComboBox()
        self.codegen_provider_combo.addItem("OpenAI", "openai")
        self.codegen_provider_combo.addItem("Anthropic", "anthropic")
        self.codegen_provider_combo.addItem("Google Gemini", "gemini")
        self.codegen_provider_combo.addItem("🦙 Ollama (локально)", "local")
        self.codegen_provider_combo.addItem("LiteLLM", "litellm")
        self.codegen_provider_combo.currentIndexChanged.connect(
            self._on_codegen_provider_changed
        )
        codegen_layout.addRow(self.tr("Провайдер:"), self.codegen_provider_combo)

        # Модель для Codegen
        self.codegen_model_combo = RefreshOnOpenComboBox()
        self.codegen_model_combo.setMinimumWidth(250)
        self.codegen_model_combo.currentIndexChanged.connect(
            self._on_codegen_model_selected
        )
        self.codegen_model_combo.set_before_popup_callback(
            lambda: self._provider_models.handle_popup("codegen")
        )
        codegen_layout.addRow(self.tr("Модель:"), self.codegen_model_combo)
        self.codegen_model_status_label = QLabel("")
        self.codegen_model_status_label.setWordWrap(True)
        self.codegen_model_status_label.setStyleSheet("color: #888;")
        codegen_layout.addRow("", self.codegen_model_status_label)

        self.codegen_stability_warning_label = QLabel(
            self.tr("⚠️ стабильно работает с gemini и openaiGemini")
        )
        self.codegen_stability_warning_label.setWordWrap(True)
        self.codegen_stability_warning_label.setStyleSheet("color: #d19a66;")
        codegen_layout.addRow("", self.codegen_stability_warning_label)

        self.codegen_litellm_base_url_label = QLabel(self.tr("LiteLLM base URL:"))
        self.codegen_litellm_base_url_edit = QLineEdit()
        self.codegen_litellm_base_url_edit.setPlaceholderText(
            self.tr("Например: http://localhost:4000")
        )
        self.codegen_litellm_base_url_label.setVisible(False)
        self.codegen_litellm_base_url_edit.setVisible(False)
        codegen_layout.addRow(
            self.codegen_litellm_base_url_label, self.codegen_litellm_base_url_edit
        )

        self.codegen_litellm_api_key_label = QLabel(self.tr("LiteLLM API key:"))
        self.codegen_litellm_api_key_edit = QLineEdit()
        self.codegen_litellm_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.codegen_litellm_api_key_edit.setPlaceholderText(self.tr("Опционально"))
        self.codegen_litellm_api_key_label.setVisible(False)
        self.codegen_litellm_api_key_edit.setVisible(False)
        codegen_layout.addRow(
            self.codegen_litellm_api_key_label, self.codegen_litellm_api_key_edit
        )

        layout.addWidget(self.codegen_group)
        self.codegen_group.setVisible(self._codegen_enabled)

        # Кнопка обновления списка моделей
        refresh_row = QHBoxLayout()
        self.refresh_models_btn = QPushButton(self.tr("🔄 Обновить список моделей"))
        self.refresh_models_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.refresh_models_btn.clicked.connect(self._refresh_installed_models)
        refresh_row.addWidget(self.refresh_models_btn)
        refresh_row.addStretch()
        layout.addLayout(refresh_row)

        # === Группа: API ключи ===
        self.api_keys_group = QGroupBox(self.tr("API ключи (облачные провайдеры)"))
        api_layout = QFormLayout(self.api_keys_group)
        api_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # OpenAI
        openai_row = QHBoxLayout()
        self.openai_key_edit = QLineEdit()
        self.openai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key_edit.setPlaceholderText("sk-...")
        openai_row.addWidget(self.openai_key_edit)
        self.openai_check_mode_combo = QComboBox()
        openai_row.addWidget(self.openai_check_mode_combo)
        self.openai_check_btn = QPushButton(self.tr("Проверить"))
        self.openai_check_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.openai_check_btn.clicked.connect(lambda: self._validate_api_key("openai"))
        openai_row.addWidget(self.openai_check_btn)
        attach_provider_key_assistant(openai_row, "openai", self)
        api_layout.addRow("OpenAI API Key:", openai_row)
        self.openai_key_status_label = QLabel("")
        self.openai_key_status_label.setWordWrap(True)
        self.openai_key_status_label.setStyleSheet("color: #888;")
        api_layout.addRow("", self.openai_key_status_label)
        self._register_provider_key_controls("openai")

        # Anthropic
        anthropic_row = QHBoxLayout()
        self.anthropic_key_edit = QLineEdit()
        self.anthropic_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.anthropic_key_edit.setPlaceholderText("sk-ant-...")
        anthropic_row.addWidget(self.anthropic_key_edit)
        self.anthropic_check_mode_combo = QComboBox()
        anthropic_row.addWidget(self.anthropic_check_mode_combo)
        self.anthropic_check_btn = QPushButton(self.tr("Проверить"))
        self.anthropic_check_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.anthropic_check_btn.clicked.connect(
            lambda: self._validate_api_key("anthropic")
        )
        anthropic_row.addWidget(self.anthropic_check_btn)
        attach_provider_key_assistant(anthropic_row, "anthropic", self)
        api_layout.addRow("Anthropic API Key:", anthropic_row)
        self.anthropic_key_status_label = QLabel("")
        self.anthropic_key_status_label.setWordWrap(True)
        self.anthropic_key_status_label.setStyleSheet("color: #888;")
        api_layout.addRow("", self.anthropic_key_status_label)
        self._register_provider_key_controls("anthropic")

        # Gemini
        gemini_row = QHBoxLayout()
        self.gemini_key_edit = QLineEdit()
        self.gemini_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_key_edit.setPlaceholderText("AIza...")
        gemini_row.addWidget(self.gemini_key_edit)
        self.gemini_check_mode_combo = QComboBox()
        gemini_row.addWidget(self.gemini_check_mode_combo)
        self.gemini_check_btn = QPushButton(self.tr("Проверить"))
        self.gemini_check_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.gemini_check_btn.clicked.connect(lambda: self._validate_api_key("gemini"))
        gemini_row.addWidget(self.gemini_check_btn)
        attach_provider_key_assistant(gemini_row, "gemini", self)
        api_layout.addRow("Gemini API Key:", gemini_row)
        self.gemini_key_status_label = QLabel("")
        self.gemini_key_status_label.setWordWrap(True)
        self.gemini_key_status_label.setStyleSheet("color: #888;")
        api_layout.addRow("", self.gemini_key_status_label)
        self._register_provider_key_controls("gemini")

        layout.addWidget(self.api_keys_group)

        # === Группа: Локальные модели ===
        self.local_group = QGroupBox(self.tr("Локальные модели (Ollama)"))
        local_layout = QFormLayout(self.local_group)
        local_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.ollama_url_edit = QLineEdit()
        self.ollama_url_edit.setText("http://localhost:11434/v1")
        self.ollama_url_edit.setPlaceholderText("http://localhost:11434/v1")
        local_layout.addRow(self.tr("URL сервера:"), self.ollama_url_edit)

        # Выбор модели для скачивания
        model_row = QHBoxLayout()
        self.model_combo = QComboBox()
        for model in OLLAMA_VISION_MODELS:
            self.model_combo.addItem(
                f"{model['name']} ({model['size_gb']} GB) - {model['description']}",
                model["name"],
            )
        model_row.addWidget(self.model_combo)
        self.download_model_btn = QPushButton(self.tr("Скачать"))
        self.download_model_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.download_model_btn.clicked.connect(self._download_model)
        model_row.addWidget(self.download_model_btn)
        local_layout.addRow(self.tr("Скачать модель:"), model_row)

        # Прогресс
        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_status_label = QLabel("")
        self.download_status_label.setVisible(False)
        local_layout.addRow(self.tr("Прогресс:"), self.download_progress)
        local_layout.addRow("", self.download_status_label)

        # Быстрые действия
        quick_row = QHBoxLayout()
        self.check_ollama_btn = QPushButton(self.tr("Проверить Ollama"))
        self.check_ollama_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.check_ollama_btn.clicked.connect(self._check_ollama)
        quick_row.addWidget(self.check_ollama_btn)

        self.help_btn = QPushButton(self.tr("Справка"))
        self.help_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.help_btn.clicked.connect(self._show_help)
        quick_row.addWidget(self.help_btn)
        quick_row.addStretch()
        local_layout.addRow("", quick_row)

        layout.addWidget(self.local_group)

        # === Группа: Кастомный промпт ===
        self.prompt_group = QGroupBox(self.tr("Кастомный промпт (опционально)"))
        prompt_layout = QVBoxLayout(self.prompt_group)

        prompt_hint = QLabel(
            self.tr(
                "Добавьте дополнительные инструкции для AI. "
                "Оставьте пустым для использования стандартного промпта."
            )
        )
        prompt_hint.setWordWrap(True)
        prompt_hint.setStyleSheet("color: gray; font-size: 11px;")
        prompt_layout.addWidget(prompt_hint)

        self.custom_prompt_edit = QTextEdit()
        self.custom_prompt_edit.setPlaceholderText(
            self.tr(
                "Например:\n"
                "- Предпочитай контрастные параметры\n"
                "- Фокусируйся на выделении мелких объектов\n"
                "- Игнорируй фон изображения"
            )
        )
        self.custom_prompt_edit.setMaximumHeight(100)
        prompt_layout.addWidget(self.custom_prompt_edit)

        layout.addWidget(self.prompt_group)
        self.prompt_group.setVisible(False)  # По умолчанию скрыт

        layout.addStretch()

        # Завершаем scroll area
        scroll.setWidget(content)
        main_layout.addWidget(scroll)
        self._provider_models = ProviderModelsController(
            host=self,
            cv_provider_combo=self.cv_provider_combo,
            cv_model_combo=self.cv_model_combo,
            codegen_provider_combo=self.codegen_provider_combo,
            codegen_model_combo=self.codegen_model_combo,
            provider_key_edits={
                "openai": self.openai_key_edit,
                "anthropic": self.anthropic_key_edit,
                "gemini": self.gemini_key_edit,
            },
            update_cv_models=self._update_cv_models,
            update_codegen_models=lambda provider: self._update_codegen_models(provider),
            secret_reader=get_secret if _SECRETS_AVAILABLE else None,
        )

        # Обновляем видимость групп
        self._on_mode_changed()
        # Инициализируем модели для провайдеров
        self._on_cv_provider_changed()
        if self._codegen_enabled:
            self._on_codegen_provider_changed()
        self._update_model_status_labels()

        # Подключаем обновление при завершении ввода ключа
        self.openai_key_edit.editingFinished.connect(self._refresh_installed_models)
        self.openai_key_edit.textChanged.connect(
            lambda *_args: self._provider_models.reset_state("openai")
        )
        self.anthropic_key_edit.editingFinished.connect(self._refresh_installed_models)
        self.anthropic_key_edit.textChanged.connect(
            lambda *_args: self._provider_models.reset_state("anthropic")
        )
        self.gemini_key_edit.editingFinished.connect(self._refresh_installed_models)
        self.gemini_key_edit.textChanged.connect(
            lambda *_args: self._provider_models.reset_state("gemini")
        )
        self.codegen_litellm_base_url_edit.editingFinished.connect(self.save_settings)
        self.codegen_litellm_api_key_edit.editingFinished.connect(self.save_settings)

    def _on_mode_changed(self, index=None):
        """Обработчик смены режима."""
        mode = self.mode_combo.currentData()
        if not mode:
            mode = "heuristic"

        llm_enabled = mode in ("llm_assisted", "llm_only")

        # Показываем/скрываем ТОЛЬКО CV группу (режим автоподбора влияет только на CV)
        self.cv_group.setVisible(llm_enabled)

        # Приватный codegen UI скрываем в community/public режиме.
        self.codegen_group.setVisible(self._codegen_enabled)

        # API ключи и Ollama показываем всегда (нужны для Codegen тоже)
        self.api_keys_group.setVisible(True)
        self.local_group.setVisible(True)

        self.prompt_group.setVisible(llm_enabled)

        # Автосохранение при изменении режима (только если не загружаемся)
        if not self._loading:
            self.save_settings()

    def _on_delegate_algorithm_toggled(self, _checked=None):
        if not self._loading:
            self.save_settings()

    def _on_cv_provider_changed(self, index=None):
        """Обработчик смены провайдера для CV."""
        if self._loading:
            return
        provider = self.cv_provider_combo.currentData()
        if provider:
            self._update_cv_models(provider)
            self._update_cv_model_status_label()
            # Сохраняем выбор провайдера
            if _SECRETS_AVAILABLE:
                set_secret("LLM_CV_PROVIDER", provider)
            self.save_settings()

    def _on_codegen_provider_changed(self, index=None):
        """Обработчик смены провайдера для Codegen."""
        if not self._codegen_enabled:
            return
        if self._loading:
            return
        provider = self.codegen_provider_combo.currentData()
        if provider:
            try:
                self._update_codegen_provider_specific_fields(provider)
            except Exception:
                pass
            self._update_codegen_models(provider)
            self._update_codegen_model_status_label()
            # Сохраняем выбор провайдера
            if _SECRETS_AVAILABLE:
                set_secret("LLM_CODEGEN_PROVIDER", provider)
            self.save_settings()

    def _update_codegen_provider_specific_fields(self, provider: str) -> None:
        show_litellm = self._codegen_enabled and provider == "litellm"
        self.codegen_litellm_base_url_label.setVisible(show_litellm)
        self.codegen_litellm_base_url_edit.setVisible(show_litellm)
        self.codegen_litellm_api_key_label.setVisible(show_litellm)
        self.codegen_litellm_api_key_edit.setVisible(show_litellm)

    def _update_model_status_labels(self) -> None:
        self._update_cv_model_status_label()
        if self._codegen_enabled:
            self._update_codegen_model_status_label()

    def _decorate_cv_model_combo_items(self) -> None:
        base_role = Qt.ItemDataRole.UserRole + 10
        for idx in range(self.cv_model_combo.count()):
            base_text = self.cv_model_combo.itemData(idx, base_role)
            if not base_text:
                base_text = self.cv_model_combo.itemText(idx)
                self.cv_model_combo.setItemData(idx, base_text, base_role)
            self.cv_model_combo.setItemText(idx, str(base_text))
            self.cv_model_combo.setItemData(idx, None, Qt.ItemDataRole.ToolTipRole)

    def _update_cv_model_status_label(self) -> None:
        if not str(self.cv_provider_combo.currentData() or "").strip() or not str(
            self.cv_model_combo.currentData() or ""
        ).strip():
            self.cv_model_status_label.setText(
                self.tr("Эта модель используется только для анализа изображений и автоподбора CV.")
            )
            self.cv_model_status_label.setStyleSheet("color: #888;")
            return

        self.cv_model_status_label.setText(
            self.tr(
                "CV: выбранная модель будет получать изображение напрямую. "
                "Если провайдер не поддерживает image input, его ошибка будет показана напрямую."
            )
        )
        self.cv_model_status_label.setStyleSheet("color: #2e7d32;")

    def _update_codegen_model_status_label(self) -> None:
        if not self._codegen_enabled:
            self.codegen_model_status_label.clear()
            return
        provider = str(self.codegen_provider_combo.currentData() or "").strip()
        model = str(
            self.codegen_model_combo.currentData()
            or self.codegen_model_combo.currentText()
            or ""
        ).strip()

        if provider == "litellm":
            text = self.tr(
                "Screph Code: модель независима от CV-модели; поддержка vision здесь не требуется."
            )
        elif provider and model:
            text = self.tr(
                "Screph Code: можно использовать отдельную модель; она не влияет на CV-анализ изображений."
            )
        else:
            text = self.tr(
                "Screph Code: выберите отдельную модель для генерации кода при необходимости."
            )
        self.codegen_model_status_label.setText(text)
        self.codegen_model_status_label.setStyleSheet("color: #888;")

    def _update_cv_models(self, provider: str):
        """Обновляет список моделей для CV."""
        self.cv_model_combo.blockSignals(True)
        self.cv_model_combo.clear()

        # Проверка API ключа
        has_key = True
        if provider == "openai":
            has_key = bool(
                self.openai_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("OPENAI_API_KEY"))
            )
        elif provider == "anthropic":
            has_key = bool(
                self.anthropic_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("ANTHROPIC_API_KEY"))
            )
        elif provider == "gemini":
            has_key = bool(
                self.gemini_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("GEMINI_API_KEY"))
            )

        if not has_key and provider != "local":
            self.cv_model_combo.addItem(self.tr("⚠️ Введите API ключ ниже"), "")
            self.cv_model_combo.setEnabled(False)
            self.cv_model_combo.blockSignals(False)
            self._update_cv_model_status_label()
            return

        self.cv_model_combo.setEnabled(True)

        if provider == "local":
            installed = self._get_installed_ollama_models()
            for model_name in installed:
                self.cv_model_combo.addItem(f"🦙 {model_name}", model_name)
            if not installed:
                self.cv_model_combo.addItem(
                    self.tr("⚠️ Нет моделей (скачайте ниже)"), ""
                )
        elif provider in self._dynamic_model_providers:
            saved_model = ""
            if _SECRETS_AVAILABLE:
                saved_model = get_secret(f"LLM_CV_MODEL_{provider.upper()}", "")
            self._provider_models.populate_combo(
                provider, self.cv_model_combo, saved_model
            )
        else:
            models = self.PROVIDER_MODELS.get(provider, [])
            for model_id, model_name in models:
                self.cv_model_combo.addItem(model_name, model_id)

        # Восстанавливаем последний выбор
        if _SECRETS_AVAILABLE and provider not in self._dynamic_model_providers:
            saved_model = get_secret(f"LLM_CV_MODEL_{provider.upper()}", "")
            if saved_model:
                idx = self.cv_model_combo.findData(saved_model)
                if idx >= 0:
                    self.cv_model_combo.setCurrentIndex(idx)

        self._decorate_cv_model_combo_items()
        self.cv_model_combo.blockSignals(False)
        self._update_cv_model_status_label()

    def _update_codegen_models(self, provider: str, *, force_refresh: bool = False):
        """Обновляет список моделей для Codegen."""
        if not self._codegen_enabled:
            return
        self.codegen_model_combo.blockSignals(True)
        self.codegen_model_combo.clear()

        try:
            self.codegen_model_combo.setEditable(provider == "litellm")
        except Exception:
            pass

        # Проверка API ключа
        has_key = True
        if provider == "openai":
            has_key = bool(
                self.openai_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("OPENAI_API_KEY"))
            )
        elif provider == "anthropic":
            has_key = bool(
                self.anthropic_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("ANTHROPIC_API_KEY"))
            )
        elif provider == "gemini":
            has_key = bool(
                self.gemini_key_edit.text().strip()
                or (_SECRETS_AVAILABLE and get_secret("GEMINI_API_KEY"))
            )
        elif provider == "litellm":
            has_key = True

        if not has_key and provider != "local":
            self.codegen_model_combo.addItem(self.tr("⚠️ Введите API ключ ниже"), "")
            self.codegen_model_combo.setEnabled(False)
            self.codegen_model_combo.blockSignals(False)
            self._update_codegen_model_status_label()
            return

        self.codegen_model_combo.setEnabled(True)

        if provider == "local":
            installed = self._get_installed_ollama_models()
            for model_name in installed:
                self.codegen_model_combo.addItem(f"🦙 {model_name}", model_name)
            if not installed:
                self.codegen_model_combo.addItem(
                    self.tr("⚠️ Нет моделей (скачайте ниже)"), ""
                )
        elif provider == "litellm":
            litellm_models: list[str] = []
            try:
                api_base = self.codegen_litellm_base_url_edit.text().strip()
                api_key = self.codegen_litellm_api_key_edit.text().strip()
                if _SECRETS_AVAILABLE:
                    if not api_base:
                        api_base = get_secret("LITELLM_API_BASE", "") or ""
                    if not api_key:
                        api_key = get_secret("LITELLM_API_KEY", "") or ""
                litellm_models, source = get_litellm_models_cached(
                    api_base=str(api_base or ""),
                    api_key=str(api_key or ""),
                    timeout_s=2.5,
                    force_refresh=bool(force_refresh),
                )
                logger.info(
                    "litellm.models source=%s count=%s base=%s",
                    source,
                    len(litellm_models),
                    str(api_base or ""),
                )
            except Exception:
                litellm_models = []

            if litellm_models:
                for m in litellm_models:
                    self.codegen_model_combo.addItem(m, m)
            else:
                models = self.PROVIDER_MODELS.get(provider, [])
                for model_id, model_name in models:
                    self.codegen_model_combo.addItem(model_name, model_id)
        elif provider in self._dynamic_model_providers:
            saved_model = ""
            if _SECRETS_AVAILABLE:
                saved_model = get_secret(
                    f"LLM_CODEGEN_MODEL_{provider.upper()}", ""
                )
            self._provider_models.populate_combo(
                provider, self.codegen_model_combo, saved_model
            )
        else:
            models = self.PROVIDER_MODELS.get(provider, [])
            for model_id, model_name in models:
                self.codegen_model_combo.addItem(model_name, model_id)

        # Восстанавливаем последний выбор
        if _SECRETS_AVAILABLE and provider not in self._dynamic_model_providers:
            saved_model = get_secret(f"LLM_CODEGEN_MODEL_{provider.upper()}", "")
            if saved_model:
                idx = self.codegen_model_combo.findData(saved_model)
                if idx >= 0:
                    self.codegen_model_combo.setCurrentIndex(idx)
                else:
                    try:
                        self.codegen_model_combo.setCurrentText(saved_model)
                    except Exception:
                        pass

        self.codegen_model_combo.blockSignals(False)
        self._update_codegen_model_status_label()
        self.save_settings()

    PROVIDER_MODELS = GUI_PROVIDER_MODELS

    def _populate_model_options(self):
        """Инициализирует комбобокс моделей."""
        self.model_select_combo.clear()
        # Пустой по умолчанию, заполняется при выборе провайдера

    def _update_model_options_for_provider(self, provider: str):
        """Обновляет список моделей для выбранного провайдера."""
        self._update_cv_models(provider)

    def _update_codegen_model_options_for_provider(self, provider: str):
        """Обновляет список моделей для Codegen."""
        self._update_codegen_models(provider)

    def _on_cv_model_selected(self, index: int):
        """Обработчик выбора модели CV."""
        if self._loading:
            return
        model_id = self.cv_model_combo.currentData()
        provider = self.cv_provider_combo.currentData()
        self._update_cv_model_status_label()

        if model_id and provider and _SECRETS_AVAILABLE:
            set_secret(f"LLM_CV_MODEL_{provider.upper()}", model_id)
            self.save_settings()

    def _on_codegen_model_selected(self, index: int):
        """Обработчик выбора модели Codegen."""
        if not self._codegen_enabled:
            return
        if self._loading:
            return
        model_id = self.codegen_model_combo.currentData()
        provider = self.codegen_provider_combo.currentData()
        self._update_codegen_model_status_label()

        if provider == "litellm":
            model_text = (self.codegen_model_combo.currentText() or "").strip()
            if model_text and _SECRETS_AVAILABLE:
                set_secret(f"LLM_CODEGEN_MODEL_{provider.upper()}", model_text)
                self.save_settings()
            return

        if model_id and provider and _SECRETS_AVAILABLE:
            set_secret(f"LLM_CODEGEN_MODEL_{provider.upper()}", model_id)
            self.save_settings()

    def _on_model_selected(self, index: int):
        """Обработчик выбора модели (для совместимости)."""
        self._on_cv_model_selected(index)

    def _populate_unified_mode_combo(self):
        """Заполняет комбобокс режимами (упрощённый)."""
        current_mode = self.mode_combo.currentData()
        blocker = QSignalBlocker(self.mode_combo)
        self.mode_combo.clear()
        self.mode_combo.addItem("📊 " + self.tr("Только эвристики"), "heuristic")
        self.mode_combo.addItem("✨ " + self.tr("Только LLM"), "llm_only")
        self.mode_combo.addItem(
            "📊 + LLM " + self.tr("(комбинированный)"), "llm_assisted"
        )

        # Восстанавливаем выбор текущего конфига если возможно
        target = current_mode
        if not target and _CONFIG_AVAILABLE:
            config = get_config()
            target = (
                config.mode.value
                if hasattr(config.mode, "value")
                else str(config.mode).split(".")[-1].lower()
            )
        if target:
            idx = self.mode_combo.findData(target)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)

    def _get_installed_ollama_models(self) -> list:
        """Получает список установленных моделей Ollama."""
        try:
            import requests

            url = (
                self.ollama_url_edit.text().strip()
                if hasattr(self, "ollama_url_edit")
                else "http://localhost:11434/v1"
            )
            base_url = url.replace("/v1", "")
            response = requests.get(f"{base_url}/api/tags", timeout=2.0)
            if response.status_code == 200:
                data = response.json()
                models = [m.get("name", "") for m in data.get("models", [])]
                return models
        except Exception:
            pass
        return []

    def _refresh_installed_models(self):
        """Обновляет список установленных моделей в комбобоксе."""
        # Обновляем модели для текущих провайдеров
        cv_provider = self.cv_provider_combo.currentData()
        codegen_provider = self.codegen_provider_combo.currentData()

        if cv_provider:
            self._update_cv_models(cv_provider)

        if codegen_provider:
            self._update_codegen_models(codegen_provider, force_refresh=True)

        message = self.tr("Список моделей обновлён")
        if cv_provider in self._dynamic_model_providers or codegen_provider in self._dynamic_model_providers:
            message = self.tr(
                "Списки обновлены. Для OpenAI, Anthropic и Gemini актуальные модели загружаются при открытии выпадающего списка."
            )

        QMessageBox.information(self, self.tr("Обновлено"), message)


    def _register_provider_key_controls(self, provider_name: str) -> None:
        combo = getattr(self, f"{provider_name}_check_mode_combo", None)
        button = getattr(self, f"{provider_name}_check_btn", None)
        status_label = getattr(self, f"{provider_name}_key_status_label", None)
        if combo is None or button is None or status_label is None:
            return

        self._provider_key_mode_combos[provider_name] = combo
        self._provider_key_buttons[provider_name] = button
        self._provider_key_status_labels[provider_name] = status_label
        combo.currentIndexChanged.connect(
            lambda _index, p=provider_name: self._update_api_key_check_mode_ui(p)
        )
        self._populate_api_key_check_modes(provider_name)

    def _populate_api_key_check_modes(self, provider: str) -> None:
        combo = self._provider_key_mode_combos.get(provider)
        if combo is None:
            return

        current_mode = combo.currentData()
        blocker = QSignalBlocker(combo)
        combo.clear()
        for option in get_provider_key_check_options(provider):
            combo.addItem(option.label, option.key)

        if current_mode:
            idx = combo.findData(current_mode)
            if idx >= 0:
                combo.setCurrentIndex(idx)

        if combo.currentIndex() < 0 and combo.count():
            combo.setCurrentIndex(0)

        del blocker
        self._update_api_key_check_mode_ui(provider)

    def _update_api_key_check_mode_ui(self, provider: str) -> None:
        combo = self._provider_key_mode_combos.get(provider)
        button = self._provider_key_buttons.get(provider)
        if combo is None or button is None:
            return
        button.setToolTip(combo.currentText())

    def _get_api_key_check_mode(self, provider: str) -> str:
        combo = self._provider_key_mode_combos.get(str(provider or "").strip().lower())
        if combo is None:
            return "quick"
        return str(combo.currentData() or "quick")

    def _get_api_key_check_mode_label(self, provider: str) -> str:
        combo = self._provider_key_mode_combos.get(str(provider or "").strip().lower())
        if combo is None:
            return "Quick check"
        return str(combo.currentText() or "Quick check")

    def _validate_api_key(self, provider: str):
        """Validate a provider API key."""
        if provider == "openai":
            api_key = self.openai_key_edit.text().strip()
        elif provider == "anthropic":
            api_key = self.anthropic_key_edit.text().strip()
        elif provider == "gemini":
            api_key = self.gemini_key_edit.text().strip()
        else:
            return

        if not api_key:
            QMessageBox.warning(self, self.tr("Error"), self.tr("Enter an API key first"))
            return

        button = self._provider_key_buttons.get(provider)
        status_label = self._get_api_key_status_label(provider)
        check_mode = self._get_api_key_check_mode(provider)
        check_mode_label = self._get_api_key_check_mode_label(provider)

        if button is not None:
            button.setEnabled(False)
            button.setText(self.tr("Checking..."))
        if status_label is not None:
            status_label.setStyleSheet(_API_KEY_STATUS_STYLES["neutral"])
            status_label.setText(self.tr("Check mode: {mode}...").format(mode=check_mode_label))

        self._validator_thread = APIKeyValidator(provider, api_key, check_mode, self)
        self._validator_thread.finished.connect(
            lambda result, p=provider: self._on_api_key_validated(p, result)
        )
        self._validator_thread.start()

    def _get_api_key_status_label(self, provider: str):
        return self._provider_key_status_labels.get(str(provider or "").strip().lower())

    def _set_api_key_status(self, provider: str, level: str, message: str) -> None:
        status_label = self._get_api_key_status_label(provider)
        if status_label is None:
            return
        status_label.setStyleSheet(
            _API_KEY_STATUS_STYLES.get(level, _API_KEY_STATUS_STYLES["neutral"])
        )
        status_label.setText(message)

    def _on_api_key_validated(self, provider: str, result):
        """Handle the result of an API-key validation run."""
        button = self._provider_key_buttons.get(provider)
        if button is not None:
            button.setEnabled(True)
            button.setText(self.tr("Проверить"))

        if result.ok:
            self._set_api_key_status(provider, result.level, result.message())
            self.save_settings()
            self._refresh_installed_models()
        else:
            self._set_api_key_status(provider, result.level, result.message())

    def _check_ollama(self):
        """Проверяет доступность Ollama."""
        self.check_ollama_btn.setEnabled(False)
        self.check_ollama_btn.setText(self.tr("Проверка..."))

        url = self.ollama_url_edit.text().strip()
        self._ollama_checker_thread = OllamaChecker(url, self)
        self._ollama_checker_thread.finished.connect(self._on_ollama_checked)
        self._ollama_checker_thread.start()

    def _on_ollama_checked(self, is_available: bool, message: str):
        """Обработчик результата проверки Ollama."""
        self.check_ollama_btn.setEnabled(True)
        self.check_ollama_btn.setText(self.tr("Проверить Ollama"))

        if is_available:
            QMessageBox.information(self, self.tr("Успех"), message)
        else:
            QMessageBox.warning(self, self.tr("Ошибка"), message)

    def _download_model(self):
        """Скачивает модель через Ollama."""
        model_name = self.model_combo.currentData()
        url = self.ollama_url_edit.text().strip()

        # Сначала проверяем доступность Ollama
        self.download_model_btn.setEnabled(False)
        self.download_status_label.setVisible(True)
        self.download_status_label.setText(self.tr("Проверка доступности Ollama..."))

        # Проверяем соединение и список моделей
        try:
            import requests

            base_url = url.replace("/v1", "")
            response = requests.get(f"{base_url}/api/tags", timeout=3.0)
            if response.status_code != 200:
                raise Exception(f"Статус: {response.status_code}")

            # Проверяем, установлена ли уже модель
            data = response.json()
            installed_models = [
                m.get("name", "").split(":")[0] for m in data.get("models", [])
            ]
            model_base = model_name.split(":")[0]

            if model_base in installed_models or model_name in [
                m.get("name", "") for m in data.get("models", [])
            ]:
                self.download_model_btn.setEnabled(True)
                self.download_status_label.setVisible(False)

                # Спрашиваем пользователя
                reply = QMessageBox.question(
                    self,
                    self.tr("Модель уже установлена"),
                    self.tr(
                        "Модель '{}' уже установлена.\n\nХотите обновить её до последней версии?"
                    ).format(model_name),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )

                if reply == QMessageBox.StandardButton.No:
                    QMessageBox.information(
                        self,
                        self.tr("Модель готова"),
                        self.tr("Модель '{}' готова к использованию!").format(
                            model_name
                        ),
                    )
                    return

                # Пользователь хочет обновить — продолжаем скачивание
                self.download_model_btn.setEnabled(False)
                self.download_status_label.setVisible(True)

        except Exception as e:
            self.download_model_btn.setEnabled(True)
            self.download_status_label.setVisible(False)
            self._show_ollama_not_available_dialog()
            return

        # Ollama доступен, начинаем скачивание
        self.download_progress.setVisible(True)
        self.download_progress.setValue(0)
        self.download_status_label.setText(self.tr("Начинаем скачивание..."))

        self._model_puller_thread = OllamaModelPuller(model_name, url, self)
        self._model_puller_thread.progress.connect(self._on_download_progress)
        self._model_puller_thread.finished_signal.connect(self._on_download_finished)
        self._model_puller_thread.start()

    def _show_ollama_not_available_dialog(self):
        """Показывает диалог с инструкциями по установке Ollama."""
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Ollama не доступен"))
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)

        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setOpenExternalLinks(True)
        label.setWordWrap(True)
        label.setText(self.tr("""
<h3>⚠️ Сервер Ollama не найден</h3>

<p>Для использования локальных LLM моделей необходимо установить и запустить Ollama.</p>

<h4>Шаги установки:</h4>
<ol>
<li><b>Скачайте Ollama:</b> <a href="https://ollama.com/download">ollama.com/download</a></li>
<li><b>Установите</b> скачанный файл</li>
<li><b>Запустите Ollama</b> — он появится в системном трее (может запуститься автоматически)</li>
<li>Нажмите <b>«Проверить снова»</b> ниже или попробуйте скачать модель</li>
</ol>

<p style="background-color: #fff3cd; padding: 8px; border-radius: 4px;">
<b>💡 Примечание:</b> Если Ollama установлен, но не обнаружен — попробуйте 
<b>перезапустить это приложение</b> или проверьте, что Ollama запущен в трее.
</p>

<p><b>Альтернатива:</b> Используйте облачные провайдеры (OpenAI или Anthropic) — 
они не требуют установки дополнительного ПО.</p>

<p style="color: gray; font-size: 0.9em;">
Ollama — бесплатное приложение для запуска LLM моделей локально на вашем компьютере.
</p>
        """))
        lay.addWidget(label)

        btn_row = QHBoxLayout()

        open_download_btn = QPushButton(self.tr("Открыть страницу загрузки"))
        open_download_btn.clicked.connect(
            lambda: self._open_url("https://ollama.com/download")
        )
        btn_row.addWidget(open_download_btn)

        retry_btn = QPushButton(self.tr("Проверить снова"))
        retry_btn.clicked.connect(lambda: self._retry_ollama_check(dlg))
        btn_row.addWidget(retry_btn)

        btn_row.addStretch()

        close_btn = QPushButton(self.tr("Закрыть"))
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(close_btn)

        lay.addLayout(btn_row)
        dlg.exec()

    def _retry_ollama_check(self, dialog):
        """Повторяет проверку Ollama и закрывает диалог при успехе."""
        try:
            import requests

            url = self.ollama_url_edit.text().strip()
            base_url = url.replace("/v1", "")
            response = requests.get(f"{base_url}/api/tags", timeout=3.0)
            if response.status_code == 200:
                dialog.accept()
                QMessageBox.information(
                    self,
                    self.tr("Ollama доступен!"),
                    self.tr(
                        "Сервер Ollama успешно обнаружен. Теперь вы можете скачать модель."
                    ),
                )
            else:
                QMessageBox.warning(
                    self,
                    self.tr("Ollama недоступен"),
                    self.tr("Сервер Ollama не отвечает. Убедитесь, что он запущен."),
                )
        except Exception as e:
            QMessageBox.warning(
                self,
                self.tr("Ollama недоступен"),
                self.tr("Не удалось подключиться к Ollama: {}").format(str(e)),
            )

    def _open_url(self, url: str):
        """Открывает URL в браузере."""
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl

        QDesktopServices.openUrl(QUrl(url))

    def _on_download_progress(self, percent: int, status: str):
        """Обработчик прогресса скачивания."""
        self.download_progress.setValue(percent)
        self.download_status_label.setText(status)

    def _on_download_finished(self, success: bool, message: str):
        """Обработчик завершения скачивания."""
        self.download_model_btn.setEnabled(True)
        self.download_progress.setVisible(False)
        self.download_status_label.setVisible(False)

        if success:
            QMessageBox.information(self, self.tr("Успех"), message)
        else:
            # Проверяем, связана ли ошибка с недоступностью Ollama
            if (
                "Connection" in message
                or "10061" in message
                or "refused" in message.lower()
            ):
                self._show_ollama_not_available_dialog()
            else:
                QMessageBox.warning(self, self.tr("Ошибка"), message)

    def _show_help(self):
        """Показывает справку."""
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Справка по LLM"))
        dlg.setMinimumWidth(500)
        lay = QVBoxLayout(dlg)

        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setOpenExternalLinks(True)
        label.setWordWrap(True)
        label.setText(self.tr("""
<h3>Настройка LLM для автоподбора</h3>

<h4>Облачные провайдеры</h4>
<p><b>OpenAI GPT-4o:</b> Лучшее качество. Получите ключ на <a href="https://platform.openai.com/api-keys">platform.openai.com</a></p>
<p><b>Anthropic Claude:</b> Хорошее качество. Получите ключ на <a href="https://console.anthropic.com/">console.anthropic.com</a></p>

<h4>Локальные модели (бесплатно)</h4>
<p>Для использования локальных моделей:</p>
<ol>
<li>Установите <a href="https://ollama.ai/download">Ollama</a></li>
<li>Запустите Ollama (появится в трее)</li>
<li>Выберите модель и нажмите "Скачать"</li>
</ol>

<p><b>Рекомендуемые модели:</b></p>
<ul>
<li><b>moondream</b> (1.8 GB) - для слабых ПК</li>
<li><b>llava</b> (4.7 GB) - хороший баланс</li>
<li><b>llava:13b</b> (8 GB) - высшее качество</li>
</ul>
        """))
        lay.addWidget(label)

        close_btn = QPushButton(self.tr("Закрыть"))
        close_btn.clicked.connect(dlg.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        dlg.exec()

    def _load_settings(self):
        """Загружает настройки."""
        # Загружаем API ключи из secrets_config
        if _SECRETS_AVAILABLE:
            openai_key = get_secret("OPENAI_API_KEY", "")
            if openai_key:
                self.openai_key_edit.setText(openai_key)

            anthropic_key = get_secret("ANTHROPIC_API_KEY", "")
            if anthropic_key:
                self.anthropic_key_edit.setText(anthropic_key)

            gemini_key = get_secret("GEMINI_API_KEY", "")
            if gemini_key:
                self.gemini_key_edit.setText(gemini_key)

            ollama_url = get_secret("LLM_LOCAL_URL", "http://localhost:11434/v1")
            self.ollama_url_edit.setText(ollama_url)

            if self._codegen_enabled:
                litellm_base = get_secret("LITELLM_API_BASE", "")
                if litellm_base:
                    self.codegen_litellm_base_url_edit.setText(litellm_base)

                litellm_key = get_secret("LITELLM_API_KEY", "")
                if litellm_key:
                    self.codegen_litellm_api_key_edit.setText(litellm_key)

            # Загружаем кастомный промпт
            custom_prompt = get_secret("LLM_CUSTOM_PROMPT", "")
            if custom_prompt:
                self.custom_prompt_edit.setText(custom_prompt)

        # Загружаем конфигурацию LLM
        if _CONFIG_AVAILABLE:
            config = get_config()

            if not self.custom_prompt_edit.toPlainText().strip() and config.llm.custom_prompt:
                self.custom_prompt_edit.setText(str(config.llm.custom_prompt))

            # Загружаем режим
            target_mode = (
                config.mode.value
                if hasattr(config.mode, "value")
                else str(config.mode).split(".")[-1].lower()
            )
            idx = self.mode_combo.findData(target_mode)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            self.delegate_algorithm_checkbox.setChecked(
                bool(getattr(config.llm, "delegate_algorithm_selection", False))
            )
            self.cv_include_full_context_checkbox.setChecked(
                bool(getattr(config.llm, "include_full_image_context", False))
            )

        # Загружаем провайдеры и модели
        if _SECRETS_AVAILABLE:
            # CV провайдер и модель
            cv_provider = get_secret("LLM_CV_PROVIDER", "openai")
            logger.info(f"Loading CV provider: {cv_provider}")
            idx = self.cv_provider_combo.findData(cv_provider)
            if idx >= 0:
                self.cv_provider_combo.setCurrentIndex(idx)
                # Загружаем модели для выбранного провайдера
                self._update_cv_models(cv_provider)

                # Восстанавливаем выбранную модель
                cv_model = get_secret(f"LLM_CV_MODEL_{cv_provider.upper()}", "")
                logger.info(f"Loading CV model: {cv_model} for provider {cv_provider}")
                if cv_model:
                    model_idx = self.cv_model_combo.findData(cv_model)
                    logger.info(
                        f"CV model index found: {model_idx}, combo has {self.cv_model_combo.count()} items"
                    )
                    if model_idx >= 0:
                        self.cv_model_combo.setCurrentIndex(model_idx)

            if self._codegen_enabled:
                # Codegen провайдер и модель
                codegen_provider = get_secret("LLM_CODEGEN_PROVIDER", "openai")
                idx = self.codegen_provider_combo.findData(codegen_provider)
                if idx >= 0:
                    self.codegen_provider_combo.setCurrentIndex(idx)
                    try:
                        self._update_codegen_provider_specific_fields(codegen_provider)
                    except Exception:
                        pass
                    # Загружаем модели для выбранного провайдера
                    self._update_codegen_models(codegen_provider)

                    # Восстанавливаем выбранную модель
                    codegen_model = get_secret(
                        f"LLM_CODEGEN_MODEL_{codegen_provider.upper()}", ""
                    )
                    if codegen_model:
                        if codegen_provider == "litellm":
                            try:
                                self.codegen_model_combo.setCurrentText(codegen_model)
                            except Exception:
                                pass
                        else:
                            model_idx = self.codegen_model_combo.findData(codegen_model)
                            if model_idx >= 0:
                                self.codegen_model_combo.setCurrentIndex(model_idx)

        self._update_model_status_labels()

    def refresh_from_external_config(self):
        previous_loading = self._loading
        self._loading = True
        try:
            self._load_settings()
        finally:
            self._loading = previous_loading

    def save_settings(self):
        """Сохраняет настройки."""
        custom_prompt = self.custom_prompt_edit.toPlainText().strip()

        # Сохраняем API ключи
        if _SECRETS_AVAILABLE:
            openai_key = self.openai_key_edit.text().strip()
            if openai_key:
                set_secret("OPENAI_API_KEY", openai_key)

            anthropic_key = self.anthropic_key_edit.text().strip()
            if anthropic_key:
                set_secret("ANTHROPIC_API_KEY", anthropic_key)

            gemini_key = self.gemini_key_edit.text().strip()
            if gemini_key:
                set_secret("GEMINI_API_KEY", gemini_key)

            ollama_url = self.ollama_url_edit.text().strip()
            if ollama_url:
                set_secret("LLM_LOCAL_URL", ollama_url)

            if self._codegen_enabled:
                litellm_base = self.codegen_litellm_base_url_edit.text().strip()
                if litellm_base:
                    set_secret("LITELLM_API_BASE", litellm_base)

                litellm_key = self.codegen_litellm_api_key_edit.text().strip()
                if litellm_key:
                    set_secret("LITELLM_API_KEY", litellm_key)

            # Сохраняем кастомный промпт
            set_secret("LLM_CUSTOM_PROMPT", custom_prompt)

        # Сохраняем конфигурацию LLM
        if _CONFIG_AVAILABLE:
            config = get_config()

            # 1. Режим
            mode_str = self.mode_combo.currentData()
            if not mode_str:
                mode_str = "heuristic"

            mode_map = {
                "heuristic": TuningMode.HEURISTIC,
                "llm_assisted": TuningMode.LLM_ASSISTED,
                "llm_only": TuningMode.LLM_ONLY,
            }
            config.mode = mode_map.get(mode_str, TuningMode.HEURISTIC)
            config.llm.enabled = mode_str != "heuristic"
            config.llm.custom_prompt = custom_prompt or None
            config.llm.delegate_algorithm_selection = bool(
                self.delegate_algorithm_checkbox.isChecked()
            )
            config.llm.include_full_image_context = bool(
                self.cv_include_full_context_checkbox.isChecked()
            )

            # 2. Провайдер и модель (берем из CV группы, так как config это CV конфиг)
            cv_provider = self.cv_provider_combo.currentData()
            cv_model = self.cv_model_combo.currentData()

            if cv_provider:
                config.llm.provider = cv_provider
            if cv_model:
                config.llm.model = cv_model

            # 3. API ключ для выбранного CV провайдера
            if config.llm.provider == "openai":
                config.llm.api_key = self.openai_key_edit.text().strip()
            elif config.llm.provider == "anthropic":
                config.llm.api_key = self.anthropic_key_edit.text().strip()
            elif config.llm.provider == "gemini":
                config.llm.api_key = self.gemini_key_edit.text().strip()

            # URL для локального
            if config.llm.provider == "local":
                config.llm.base_url = self.ollama_url_edit.text().strip()

            set_config(config)
            logger.info("LLM settings saved")

        # Сохраняем провайдеры и модели в secrets (для персистентности)
        if _SECRETS_AVAILABLE:
            # CV провайдер и модель
            cv_provider = self.cv_provider_combo.currentData()
            if cv_provider:
                set_secret("LLM_CV_PROVIDER", cv_provider)

            cv_model = self.cv_model_combo.currentData()
            if cv_model and cv_provider:
                set_secret(f"LLM_CV_MODEL_{cv_provider.upper()}", cv_model)

            if self._codegen_enabled:
                # Codegen провайдер и модель
                codegen_provider = self.codegen_provider_combo.currentData()
                if codegen_provider:
                    set_secret("LLM_CODEGEN_PROVIDER", codegen_provider)

                codegen_model = self.codegen_model_combo.currentData()
                if codegen_model and codegen_provider:
                    set_secret(
                        f"LLM_CODEGEN_MODEL_{codegen_provider.upper()}", codegen_model
                    )

        # Уведомляем другие компоненты
        if _CONFIG_AVAILABLE:
            self.settings_changed.emit()

    def retranslate_ui(self):
        """Обновляет переводы."""
        self.mode_group.setTitle(self.tr("Режим автоподбора"))
        self.mode_sync_hint_label.setText(
            self.tr(
                "Эти настройки CV синхронизированы со вкладкой 'Настройки CV'. "
                "Здесь отдельно управляются AI выбор метода и подбор параметров."
            )
        )
        self.delegate_algorithm_checkbox.setText(
            self.tr("AI выбирать метод перед подбором параметров")
        )
        self.delegate_algorithm_checkbox.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящий CV-метод, "
                "а затем подбирает параметры для него."
            )
        )
        self.cv_group.setTitle(self.tr("Модель для CV (анализ изображений)"))
        if self._codegen_enabled:
            self.codegen_group.setTitle(
                self.tr("Модель для Screph Code (генерация кода)")
            )
            self.codegen_stability_warning_label.setText(
                self.tr("⚠️ стабильно работает с gemini и openaiGemini")
            )
        self.api_keys_group.setTitle(self.tr("API ключи (облачные провайдеры)"))
        self.local_group.setTitle(self.tr("Локальные модели (Ollama)"))

        # Перезаполняем объединённый комбобокс для обновления переводов
        self._populate_unified_mode_combo()
        for provider in ("openai", "anthropic", "gemini"):
            self._populate_api_key_check_modes(provider)

        self.openai_check_btn.setText(self.tr("Проверить"))
        self.anthropic_check_btn.setText(self.tr("Проверить"))
        self.gemini_check_btn.setText(self.tr("Проверить"))
        self.download_model_btn.setText(self.tr("Скачать"))
        self.check_ollama_btn.setText(self.tr("Проверить Ollama"))
        self.help_btn.setText(self.tr("Справка"))

        self.prompt_group.setTitle(self.tr("Кастомный промпт (опционально)"))
        self._update_model_status_labels()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys

    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    window = LLMSettingsTab()
    window.setWindowTitle("LLM Settings Test")
    window.resize(600, 500)
    window.show()
    sys.exit(app.exec())
