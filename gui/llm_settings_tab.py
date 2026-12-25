from __future__ import annotations
from settings_modules.history_ui_actions import user_settings_action

from ui_common import notifications

import logging
import hashlib
import json
import re
from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from llm.core.access import LLMAccessService, LLMAccessStatus
from llm.core.catalog import LLMModelCatalogService
from llm.core.connections import LLMConnectionDefinition, LLMConnectionService
from llm.core.chatgpt import CHATGPT_ROLES
from llm.core.contracts import LLMProfile
from llm.ui.codex_connection import CodexConnectionCard
from llm.core.profiles import (
    LLMProfileService,
    choose_first_profile,
    profile_secret_key,
)
from llm.core.usage import LLMUsageStore
from llm.ui.usage import UsageSnapshot, format_usage_lines
from optional_features.codegen import is_codegen_mode_available
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.combobox import (
    clear_standard_combo_items,
    combo_item_enabled,
    set_combo_item_enabled,
)
from ui_common.palette import make_secondary
from runtime.qt_jobs import JobResult, JobStatus, QtJobController

try:
    from vision.auto_tune.config import get_config, set_config, TuningMode

    _CONFIG_AVAILABLE = True
except ImportError:
    _CONFIG_AVAILABLE = False

try:
    from secrets_config import get_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False


logger = logging.getLogger(__name__)


class _ConnectionRow:
    def __init__(
        self,
        *,
        definition: LLMConnectionDefinition,
        name_label: QLabel,
        api_key_edit: QLineEdit,
        endpoint_edit: QLineEdit | None,
        save_btn: QPushButton,
        clear_btn: QPushButton,
        status_label: QLabel,
        edit_model_btn: QPushButton | None,
    ) -> None:
        self.definition = definition
        self.name_label = name_label
        self.api_key_edit = api_key_edit
        self.endpoint_edit = endpoint_edit
        self.save_btn = save_btn
        self.clear_btn = clear_btn
        self.status_label = status_label
        self.edit_model_btn = edit_model_btn
        self.loaded_values: dict[QLineEdit, str] = {}


class LLMSettingsTab(QWidget):
    """LiteLLM profile settings for CV, Codegen, tests and voice responses."""

    settings_changed = Signal()

    def __init__(self, settings_manager, parent=None):
        profile_service = LLMProfileService(settings_manager=settings_manager)
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.profile_service = profile_service
        self.catalog_service = LLMModelCatalogService(self.profile_service)
        self.access_service = LLMAccessService(
            self.profile_service, self.catalog_service
        )
        self.connection_service = LLMConnectionService(
            self.profile_service,
            self.catalog_service,
            self.access_service,
        )
        self.usage_store = LLMUsageStore()
        self._access_jobs = QtJobController(
            self,
            current_context_revision=self._current_access_context_revision,
        )
        self._access_jobs.started.connect(self._on_access_job_started)
        self._access_jobs.finished.connect(self._on_access_job_finished)
        self._access_jobs.idle.connect(self._on_access_job_idle)
        self._codegen_enabled = is_codegen_mode_available()
        self._connection_rows: dict[str, _ConnectionRow] = {}
        self._task_model_combos: dict[str, QComboBox] = {}
        self._task_model_labels: dict[str, QLabel] = {}
        self._role_profile_combos: dict[str, QComboBox] = {}
        self._role_profile_labels: dict[str, QLabel] = {}
        self._pending_common_model: dict[str, str] | None = None
        self._common_role_selections: set[tuple[str, str]] = set()
        self._common_catalog_keys: set[tuple[str, str]] = set()
        self._common_has_any_models = False
        self._profile_editor_baseline: dict[QWidget, Any] = {}
        self._profile_editor_profile_id = ""
        self._profile_editor_is_new = False
        self._loading = True
        self._build_ui()
        self._load_settings()
        self._loading = False

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        main_layout.addWidget(self.scroll_area)

        content = QWidget()
        self.scroll_area.setWidget(content)
        install_scroll_area_content_guard(self.scroll_area, content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.mode_group = QGroupBox(self.tr("Режим автоподбора"))
        mode_layout = QFormLayout(self.mode_group)
        self.mode_sync_hint_label = QLabel(
            self.tr("CV использует профиль из назначения модели для обработки ниже.")
        )
        self.mode_sync_hint_label.setWordWrap(True)
        make_secondary(self.mode_sync_hint_label)
        mode_layout.addRow("", self.mode_sync_hint_label)

        self.mode_combo = QComboBox()
        self._configure_combo(self.mode_combo)
        self.mode_combo.addItem(self.tr("VLM"), "llm_only")
        self.mode_combo.addItem(self.tr("Эвристики (частично)"), "heuristic")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        self.mode_combo_unified = self.mode_combo
        self.mode_combo_label = QLabel(self.tr("Подбор параметров:"))
        mode_layout.addRow(self.mode_combo_label, self.mode_combo)
        self.mode_warning_label = QLabel(
            self.tr(
                "Эвристический auto-tune реализован частично и может давать неполные параметры."
            )
        )
        self.mode_warning_label.setWordWrap(True)
        self.mode_warning_label.setStyleSheet("color: #b26a00;")
        self.mode_warning_label.setVisible(False)
        mode_layout.addRow("", self.mode_warning_label)

        self.delegate_algorithm_checkbox = QCheckBox(
            self.tr("Делегировать выбор метода")
        )
        self.delegate_algorithm_checkbox.toggled.connect(self._save_if_ready)
        mode_layout.addRow(self.tr("Выбор метода:"), self.delegate_algorithm_checkbox)

        self.cv_include_full_context_checkbox = QCheckBox(
            self.tr("Отправлять основное изображение как контекст к ROI")
        )
        self.cv_include_full_context_checkbox.toggled.connect(self._save_if_ready)
        mode_layout.addRow("", self.cv_include_full_context_checkbox)

        self.global_generation_group = QGroupBox(self.tr("Generation-параметры CV"))
        gen_layout = QFormLayout(self.global_generation_group)
        self.global_generation_enabled_checkbox = QCheckBox(
            self.tr("Отправлять generation-параметры")
        )
        self.global_generation_enabled_checkbox.toggled.connect(self._save_if_ready)
        gen_layout.addRow("", self.global_generation_enabled_checkbox)

        self.global_temperature_enabled_checkbox = QCheckBox(
            self.tr("Использовать temperature")
        )
        self.global_temperature_enabled_checkbox.toggled.connect(self._save_if_ready)
        self.global_temperature_spin = QDoubleSpinBox()
        self.global_temperature_spin.setRange(0.0, 2.0)
        self.global_temperature_spin.setDecimals(2)
        self.global_temperature_spin.setSingleStep(0.05)
        self.global_temperature_spin.valueChanged.connect(self._save_if_ready)
        temp_row = QHBoxLayout()
        temp_row.addWidget(self.global_temperature_enabled_checkbox)
        temp_row.addWidget(self.global_temperature_spin)
        gen_layout.addRow(self.tr("Temperature:"), temp_row)

        self.global_max_tokens_enabled_checkbox = QCheckBox(
            self.tr("Использовать max tokens")
        )
        self.global_max_tokens_enabled_checkbox.toggled.connect(self._save_if_ready)
        self.global_max_tokens_spin = QSpinBox()
        self.global_max_tokens_spin.setRange(1, 200000)
        self.global_max_tokens_spin.setValue(4096)
        self.global_max_tokens_spin.valueChanged.connect(self._save_if_ready)
        max_row = QHBoxLayout()
        max_row.addWidget(self.global_max_tokens_enabled_checkbox)
        max_row.addWidget(self.global_max_tokens_spin)
        gen_layout.addRow(self.tr("Max tokens:"), max_row)

        self.providers_group = QGroupBox(self.tr("Подключения к моделям"))
        self.chatgpt_card = CodexConnectionCard(self.settings_manager, self)
        self.chatgpt_card.connection_changed.connect(self._on_chatgpt_changed)
        layout.addWidget(self.chatgpt_card)
        providers_layout = QGridLayout(self.providers_group)
        providers_layout.setColumnStretch(1, 1)
        providers_layout.setColumnStretch(2, 1)
        providers_layout.setHorizontalSpacing(8)
        providers_layout.setVerticalSpacing(6)
        self._build_connection_rows(providers_layout)
        layout.addWidget(self.providers_group)

        self.common_model_group = QGroupBox(self.tr("Модель для всех задач"))
        common_layout = QFormLayout(self.common_model_group)
        self.common_model_combo = QComboBox()
        self.common_model_combo.setObjectName("llmCommonModel")
        self._configure_combo(self.common_model_combo)
        self.common_model_label = QLabel(self.tr("Общая модель:"))
        self.common_model_label.setBuddy(self.common_model_combo)
        self.common_model_combo.setAccessibleName(self.common_model_label.text())
        self.common_model_combo.currentIndexChanged.connect(
            self._on_common_model_selected
        )
        self.apply_common_model_btn = QPushButton(self.tr("Применить ко всем"))
        self.apply_common_model_btn.setObjectName("llmApplyCommonModel")
        self.apply_common_model_btn.clicked.connect(self._apply_common_model_selection)
        common_row = QHBoxLayout()
        common_row.addWidget(self.common_model_combo, 1)
        common_row.addWidget(self.apply_common_model_btn)
        common_layout.addRow(self.common_model_label, common_row)
        self.common_model_status_label = QLabel()
        self.common_model_status_label.setObjectName("llmCommonModelStatus")
        self.common_model_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.common_model_status_label.setWordWrap(True)
        common_layout.addRow(self.common_model_status_label)
        self.common_model_roles_btn = QPushButton(self.tr("Назначить модели отдельно"))
        self.common_model_roles_btn.setObjectName("llmShowIndividualModels")
        self.common_model_roles_btn.clicked.connect(
            lambda: self.focus_agent_section("roles")
        )
        common_layout.addRow(self.common_model_roles_btn)
        self.common_model_hint_label = QLabel(self._common_model_hint())
        self.common_model_hint_label.setWordWrap(True)
        common_layout.addRow(self.common_model_hint_label)
        layout.addWidget(self.common_model_group)

        self.task_models_group = QGroupBox(self.tr("Отдельные модели по задачам"))
        self.task_models_group.setCheckable(True)
        self.task_models_group.setChecked(False)
        task_group_layout = QVBoxLayout(self.task_models_group)
        self.task_models_content = QWidget(self.task_models_group)
        task_layout = QFormLayout(self.task_models_content)
        task_group_layout.addWidget(self.task_models_content)
        self.task_models_content.setVisible(False)
        self.task_models_group.toggled.connect(self.task_models_content.setVisible)
        self.agent_task_model_combo = self._create_task_model_combo("agent")
        self.cv_task_model_combo = self._create_task_model_combo("cv")
        self.test_task_model_combo = self._create_task_model_combo("test")
        self.semantic_selection_task_model_combo = self._create_task_model_combo(
            "semantic_selection"
        )
        self.model_training_task_model_combo = self._create_task_model_combo("model_training")
        if self._codegen_enabled:
            self.codegen_task_model_combo = self._create_task_model_combo("codegen")
        else:
            self.codegen_task_model_combo = None
        for role, text in self._model_role_labels().items():
            combo = self._task_model_combos.get(role)
            if combo is None:
                continue
            label = QLabel(text)
            label.setBuddy(combo)
            combo.setAccessibleName(text)
            self._task_model_labels[role] = label
            task_layout.addRow(label, combo)
        self.task_models_hint_label = QLabel(self._task_models_hint())
        self.task_models_hint_label.setWordWrap(True)
        make_secondary(self.task_models_hint_label)
        task_layout.addRow("", self.task_models_hint_label)
        layout.addWidget(self.task_models_group)

        self.profile_group = QGroupBox(self.tr("Профили подключения LiteLLM"))
        profile_layout = QFormLayout(self.profile_group)

        self.profile_combo = QComboBox()
        self._configure_combo(self.profile_combo)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        profile_layout.addRow(self.tr("Профиль подключения:"), self.profile_combo)

        self.profile_label_edit = QLineEdit()
        self.profile_label_edit.editingFinished.connect(
            self._sync_profile_id_from_label
        )
        profile_layout.addRow(self.tr("Название:"), self.profile_label_edit)

        self.profile_id_edit = QLineEdit()
        self.profile_id_edit.setPlaceholderText("main-proxy")
        profile_layout.addRow(self.tr("ID:"), self.profile_id_edit)

        self.profile_kind_combo = QComboBox()
        self.profile_kind_combo.addItem("LiteLLM Proxy", "proxy")
        self.profile_kind_combo.addItem(
            self.tr("Прямое подключение BYOK / свой сервер"), "direct"
        )
        self.profile_kind_combo.currentIndexChanged.connect(
            self._on_profile_kind_changed
        )
        profile_layout.addRow(self.tr("Тип:"), self.profile_kind_combo)

        self.profile_model_edit = QLineEdit()
        self.profile_model_edit.setObjectName("llmProfileModel")
        self.profile_model_edit.setPlaceholderText(self.tr("openai/gpt-5 или proxy alias"))
        profile_layout.addRow(self.tr("Модель:"), self.profile_model_edit)

        self.profile_api_base_edit = QLineEdit()
        self.profile_api_base_edit.setPlaceholderText("http://localhost:4000")
        profile_layout.addRow(self.tr("Proxy/base URL:"), self.profile_api_base_edit)

        self.profile_api_key_edit = QLineEdit()
        self.profile_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.profile_api_key_edit.setClearButtonEnabled(True)
        profile_layout.addRow(self.tr("API/virtual key:"), self.profile_api_key_edit)

        self.profile_timeout_spin = QSpinBox()
        self.profile_timeout_spin.setRange(1, 3600)
        self.profile_timeout_spin.setValue(60)
        profile_layout.addRow(self.tr("Timeout, sec:"), self.profile_timeout_spin)

        self.profile_retry_spin = QSpinBox()
        self.profile_retry_spin.setRange(0, 20)
        self.profile_retry_spin.setValue(2)
        profile_layout.addRow(self.tr("Retries:"), self.profile_retry_spin)

        self.profile_enabled_checkbox = QCheckBox(self.tr("Профиль включен"))
        self.profile_enabled_checkbox.setChecked(True)
        profile_layout.addRow("", self.profile_enabled_checkbox)

        profile_buttons = QHBoxLayout()
        self.new_profile_btn = QPushButton(self.tr("Новый"))
        self.new_profile_btn.clicked.connect(self._new_profile)
        profile_buttons.addWidget(self.new_profile_btn)
        self.save_profile_btn = QPushButton(self.tr("Сохранить профиль"))
        self.save_profile_btn.clicked.connect(self._save_profile)
        profile_buttons.addWidget(self.save_profile_btn)
        self.delete_profile_btn = QPushButton(self.tr("Удалить"))
        self.delete_profile_btn.clicked.connect(self._delete_profile)
        profile_buttons.addWidget(self.delete_profile_btn)
        self.delete_profile_key_btn = QPushButton(self.tr("Удалить ключ"))
        self.delete_profile_key_btn.clicked.connect(self._delete_profile_key)
        profile_buttons.addWidget(self.delete_profile_key_btn)
        self.check_profile_btn = QPushButton(self.tr("Проверить доступ"))
        self.check_profile_btn.clicked.connect(self._check_current_profile)
        profile_buttons.addWidget(self.check_profile_btn)
        profile_layout.addRow("", profile_buttons)

        self.profile_status_label = QLabel("")
        self.profile_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.profile_status_label.setWordWrap(True)
        make_secondary(self.profile_status_label)
        profile_layout.addRow("", self.profile_status_label)

        self.usage_group = QGroupBox(self.tr("Потребление и лимиты"))
        usage_layout = QVBoxLayout(self.usage_group)
        usage_actions = QHBoxLayout()
        self.usage_profile_combo = QComboBox()
        self._configure_combo(self.usage_profile_combo)
        self.usage_profile_combo.currentIndexChanged.connect(
            self._refresh_usage_summary
        )
        usage_actions.addWidget(self.usage_profile_combo, 1)
        self.refresh_usage_btn = QPushButton(self.tr("Обновить"))
        self.refresh_usage_btn.clicked.connect(
            lambda: self._refresh_usage_summary(fetch_access=True)
        )
        usage_actions.addWidget(self.refresh_usage_btn)
        usage_actions.addStretch()
        usage_layout.addLayout(usage_actions)

        self.usage_status_label = QLabel("")
        self.usage_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.usage_status_label.setWordWrap(True)
        make_secondary(self.usage_status_label)
        usage_layout.addWidget(self.usage_status_label)

        self.usage_details_edit = QTextEdit()
        self.usage_details_edit.setReadOnly(True)
        self.usage_details_edit.setMinimumHeight(120)
        self.usage_details_edit.setAcceptRichText(False)
        # An empty read-only box gave no clue what fills it.
        self.usage_details_edit.setPlaceholderText(
            self.tr("Выберите профиль и нажмите «Обновить», чтобы увидеть запросы, ошибки и лимиты.")
        )
        usage_layout.addWidget(self.usage_details_edit)
        layout.addWidget(self.usage_group)

        self.roles_group = QGroupBox(
            self.tr("Профили подключения по назначению модели")
        )
        roles_layout = QFormLayout(self.roles_group)
        self.cv_profile_combo = QComboBox()
        self.test_profile_combo = QComboBox()
        self.semantic_selection_profile_combo = QComboBox()
        self.agent_profile_combo = QComboBox()
        self.model_training_profile_combo = QComboBox()
        self.codegen_profile_combo = QComboBox()
        self._role_profile_combos = {
            "agent": self.agent_profile_combo,
            "cv": self.cv_profile_combo,
            "codegen": self.codegen_profile_combo,
            "test": self.test_profile_combo,
            "semantic_selection": self.semantic_selection_profile_combo,
            "model_training": self.model_training_profile_combo,
        }
        self.codegen_group = QWidget(self.roles_group)
        codegen_group_layout = QHBoxLayout(self.codegen_group)
        codegen_group_layout.setContentsMargins(0, 0, 0, 0)
        codegen_group_layout.addWidget(self.codegen_profile_combo)
        self.codegen_group.setVisible(self._codegen_enabled)
        for role, text in self._model_role_labels().items():
            combo = self._role_profile_combos[role]
            self._configure_combo(combo)
            combo.setObjectName(f"llmRoleProfile_{role}")
            combo.setAccessibleName(text)
            combo.currentIndexChanged.connect(self._save_roles_if_ready)
            if role == "codegen" and not self._codegen_enabled:
                continue
            label = QLabel(text)
            label.setBuddy(combo)
            self._role_profile_labels[role] = label
            roles_layout.addRow(label, self.codegen_group if role == "codegen" else combo)

        self.advanced_group = QGroupBox(self.tr("Расширенные настройки LiteLLM"))
        self.advanced_group.setCheckable(True)
        self.advanced_group.setChecked(False)
        advanced_layout = QVBoxLayout(self.advanced_group)
        advanced_layout.setContentsMargins(12, 18, 12, 12)
        advanced_layout.setSpacing(10)
        self.advanced_content = QWidget(self.advanced_group)
        advanced_content_layout = QVBoxLayout(self.advanced_content)
        advanced_content_layout.setContentsMargins(0, 0, 0, 0)
        advanced_content_layout.setSpacing(10)
        advanced_content_layout.addWidget(self.profile_group)
        advanced_content_layout.addWidget(self.roles_group)
        advanced_content_layout.addWidget(self.mode_group)
        advanced_content_layout.addWidget(self.global_generation_group)
        self.advanced_content.setVisible(False)
        advanced_layout.addWidget(self.advanced_content)
        self.advanced_group.toggled.connect(self._toggle_advanced_mode)
        layout.addWidget(self.advanced_group)

        self.prompt_group = QGroupBox(self.tr("Кастомный CV-промпт"))
        prompt_layout = QVBoxLayout(self.prompt_group)
        self.prompt_hint_label = QLabel(
            self.tr("Дополнительные инструкции добавляются к системному CV-промпту.")
        )
        self.prompt_hint_label.setWordWrap(True)
        make_secondary(self.prompt_hint_label)
        prompt_layout.addWidget(self.prompt_hint_label)
        self.custom_prompt_edit = QTextEdit()
        self.custom_prompt_edit.setMinimumHeight(90)
        self.custom_prompt_edit.textChanged.connect(self._save_if_ready)
        prompt_layout.addWidget(self.custom_prompt_edit)
        advanced_content_layout.addWidget(self.prompt_group)

        actions = QHBoxLayout()
        self.test_window_btn = QPushButton(self.tr("Открыть тест LLM"))
        self.test_window_btn.clicked.connect(self._open_test_window)
        actions.addWidget(self.test_window_btn)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()

        # Backward-compatible aliases for callers that only need a generic combo.
        self.cv_provider_combo = self.cv_profile_combo
        self.cv_model_combo = self.cv_task_model_combo
        self.model_select_combo = self.cv_task_model_combo

    def focus_agent_section(self, section: str, *, role: str = "agent") -> bool:
        """Focus a stable LLM settings section for agent navigation."""
        normalized = str(section or "").strip().lower()
        if normalized == "usage":
            target = self.usage_group
        elif normalized == "roles":
            self.task_models_group.setChecked(True)
            target = self.task_models_group
            combo = self._task_model_combos.get(
                str(role or "agent").strip().lower()
            )
            if combo is not None:
                combo.setFocus(Qt.FocusReason.OtherFocusReason)
        elif normalized in {"profiles", "profile"}:
            self.advanced_group.setChecked(True)
            target = self.profile_group
            self.profile_combo.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            logger.error("Unknown agent LLM settings section: %s", section)
            return False
        self.scroll_area.ensureWidgetVisible(target, 0, 16)
        return True

    def _configure_combo(self, combo: QComboBox) -> None:
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.setMinimumWidth(260)

    def _build_connection_rows(self, layout: QGridLayout) -> None:
        self._connection_rows.clear()
        row_index = 0
        for definition in self.connection_service.list_definitions():
            if definition.kind == "chatgpt":
                continue
            name_label = QLabel(definition.label)
            name_label.setStyleSheet("font-weight: 600;")
            api_key_edit = QLineEdit()
            api_key_edit.setObjectName(f"llmConnectionKey_{definition.id}")
            api_key_edit.setAccessibleName(
                self.tr("{provider}: API key").format(provider=definition.label)
                if definition.api_key_required else
                self.tr("{provider}: ключ (необязательно)").format(provider=definition.label)
            )
            api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            api_key_edit.setClearButtonEnabled(True)
            api_key_edit.setPlaceholderText(
                definition.key_label if definition.api_key_required
                else self.tr("Ключ (необязательно)")
            )
            endpoint_edit = None
            if definition.endpoint_editable:
                endpoint_edit = QLineEdit()
                endpoint_edit.setObjectName(f"llmConnectionEndpoint_{definition.id}")
                endpoint_edit.setAccessibleName(self.tr("{provider}: адрес сервера").format(provider=definition.label))
                endpoint_edit.setPlaceholderText(
                    definition.endpoint_placeholder or definition.endpoint_label
                )
            save_btn = QPushButton(self.tr("Подключить"))
            save_btn.setObjectName(f"llmConnectionSave_{definition.id}")
            save_btn.setToolTip(self.tr("Сохранить введённые данные подключения и проверить доступ и каталог моделей."))
            clear_btn = QPushButton(self.tr("Очистить"))
            status_label = QLabel("")
            status_label.setWordWrap(True)
            make_secondary(status_label)

            controls = QHBoxLayout()
            controls.setContentsMargins(0, 0, 0, 0)
            controls.setSpacing(6)
            controls.addWidget(api_key_edit, 1)
            if endpoint_edit is not None:
                controls.addWidget(endpoint_edit, 1)
            save_btn.clicked.connect(
                lambda _checked=False, connection_id=definition.id: self._save_connection_row(
                    connection_id
                )
            )
            clear_btn.clicked.connect(
                lambda _checked=False, connection_id=definition.id: self._clear_connection_key(
                    connection_id
                )
            )
            controls.addWidget(save_btn)
            controls.addWidget(clear_btn)
            edit_model_btn = None
            if definition.endpoint_editable:
                edit_model_btn = QPushButton(self.tr("Указать модель…"))
                edit_model_btn.setObjectName(f"llmConnectionModel_{definition.id}")
                edit_model_btn.setAccessibleName(
                    self.tr("{provider}: указать модель").format(provider=definition.label)
                )
                edit_model_btn.clicked.connect(
                    lambda _checked=False, connection_id=definition.id:
                    self._edit_connection_model(connection_id)
                )

            container = QWidget()
            container.setLayout(controls)
            layout.addWidget(name_label, row_index, 0)
            layout.addWidget(container, row_index, 1, 1, 2)
            status_host = QWidget()
            status_layout = QHBoxLayout(status_host)
            status_layout.setContentsMargins(0, 0, 0, 0)
            status_layout.addWidget(status_label, 1)
            if edit_model_btn is not None:
                status_layout.addWidget(edit_model_btn)
            layout.addWidget(status_host, row_index + 1, 1, 1, 2)
            row_index += 2

            self._connection_rows[definition.id] = _ConnectionRow(
                definition=definition,
                name_label=name_label,
                api_key_edit=api_key_edit,
                endpoint_edit=endpoint_edit,
                save_btn=save_btn,
                clear_btn=clear_btn,
                status_label=status_label,
                edit_model_btn=edit_model_btn,
            )

    def _create_task_model_combo(self, role: str) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName(f"llmTaskModel_{role}")
        self._configure_combo(combo)
        # «model · profile · state» rarely fits the themed combo width; the
        # tooltip keeps the whole choice readable.
        combo.currentTextChanged.connect(combo.setToolTip)
        combo.currentIndexChanged.connect(
            lambda _index, role_name=role: self._save_task_model_selection(role_name)
        )
        self._task_model_combos[role] = combo
        return combo

    def _toggle_advanced_mode(self, checked: bool) -> None:
        self.advanced_content.setVisible(bool(checked))
        if not self._loading:
            self._refresh_task_model_combos()

    def _model_role_labels(self) -> dict[str, str]:
        return {
            "agent": self.tr("Агент:"),
            "cv": self.tr("CV:"),
            "codegen": self.tr("Screph Code:"),
            "test": self.tr("Тест:"),
            "semantic_selection": self.tr("Семантика выделения:"),
            "model_training": self.tr("Помощник обучения моделей:"),
        }

    def _task_models_hint(self) -> str:
        return self.tr(
            "Здесь можно заменить общую модель для отдельных задач. Для агента и Screph Code "
            "это начальный выбор новых диалогов Codex в Screph и OpenHands. "
            "Модель уже открытого диалога закреплена в нём и здесь не меняется. "
            "Для аккаунта ChatGPT используйте среду Codex в Screph. "
            "Распознавание речи настраивается в разделе голосового ввода."
        )

    def _common_model_hint(self) -> str:
        return self.tr(
            "Подключите провайдера выше, выберите модель и примените её ко всем задачам. "
            "Ниже можно назначить отдельные модели. Изменения действуют для новых запросов "
            "и диалогов; выбор в открытых чатах сохраняется. "
            "Модели Codex Desktop и дополнительного подключения OpenCodex "
            "выбираются в их собственных настройках."
        )

    def _refresh_connection_rows(self) -> None:
        for connection_id, row in self._connection_rows.items():
            state = self.connection_service.get_state(connection_id)
            row.save_btn.setText(self.tr("Проверить") if state.configured else self.tr("Подключить"))
            api_key = self.connection_service.get_api_key(connection_id)
            self._refresh_connection_field(row, row.api_key_edit, api_key)
            if row.endpoint_edit is not None:
                self._refresh_connection_field(row, row.endpoint_edit,
                    state.api_base or row.definition.default_api_base
                )
            if state.authenticated:
                if state.model_count == 0:
                    detail = self.tr("Подключение доступно; сервер не вернул моделей. Укажите модель вручную.")
                else:
                    detail = self.tr("Готово: {count} моделей").format(
                        count=state.model_count
                    )
                row.status_label.setStyleSheet("color: #2e7d32;")
            elif not state.has_api_key and not state.api_base:
                detail = self.tr("Не настроено")
                make_secondary(row.status_label)
            elif state.details:
                detail = state.details
                row.status_label.setStyleSheet("color: #c62828;")
            elif state.has_api_key or state.api_base:
                detail = self.tr("Требуется обновить доступ")
                make_secondary(row.status_label)
            else:
                detail = self.tr("Не настроено")
                make_secondary(row.status_label)
            row.status_label.setText(detail)

    def _refresh_connection_field(
        self, row: _ConnectionRow, edit: QLineEdit, value: str,
    ) -> None:
        baseline = row.loaded_values.get(edit)
        if baseline is not None and edit.text() != baseline:
            if edit.text() == value:
                row.loaded_values[edit] = value
            return
        blocker = QSignalBlocker(edit)
        edit.setText(value)
        # A narrow field shows the start of the address ("http://…"), not
        # its cut-off tail; the key field is masked either way.
        if not edit.hasFocus():
            edit.setCursorPosition(0)
        row.loaded_values[edit] = value
        del blocker

    def _edit_connection_model(self, connection_id: str) -> None:
        """Open the owning profile editor without saving or discovering models."""
        row = self._connection_rows[connection_id]
        definition = row.definition
        self.advanced_group.setChecked(True)
        index = self.profile_combo.findData(definition.profile_id)
        if index >= 0:
            blocker = QSignalBlocker(self.profile_combo)
            self.profile_combo.setCurrentIndex(index)
            del blocker
            self._on_profile_selected()
        else:
            self._new_profile()
            self.profile_label_edit.setText(definition.label)
            self.profile_id_edit.setText(definition.profile_id)
            self.profile_kind_combo.setCurrentIndex(
                self.profile_kind_combo.findData(definition.kind)
            )
            # A connection definition is not evidence of a model on this server.
            self.profile_model_edit.clear()
        if row.endpoint_edit is not None:
            self.profile_api_base_edit.setText(row.endpoint_edit.text())
        self.profile_api_key_edit.setText(row.api_key_edit.text())
        self.profile_status_label.setText(
            self.tr("Укажите точный ID модели сервера и сохраните профиль. Подключение пока не изменено.")
        )
        self.profile_model_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.scroll_area.ensureWidgetVisible(self.profile_model_edit, 0, 16)

    @Slot()
    def _on_chatgpt_changed(self) -> None:
        state = self.chatgpt_card.account_state
        if state.authenticated:
            try:
                self.connection_service.ensure_profile("chatgpt")
            except Exception as exc:
                self.profile_status_label.setText(str(exc))
                return
        self._refresh_profile_combos()
        self._refresh_task_model_combos()
        self._refresh_usage_summary()
        self.settings_changed.emit()

    def _refresh_task_model_combos(self) -> None:
        current_selections = {
            role: self.profile_service.get_role_selection(role)
            for role in self._task_model_combos
        }
        available_by_role = {
            role: self.connection_service.list_available_models(
                role=role,
                include_advanced=self.advanced_group.isChecked(),
            )
            for role in self._task_model_combos
        }
        for role, combo in self._task_model_combos.items():
            combo.blockSignals(True)
            clear_standard_combo_items(combo)
            combo.addItem(self.tr("Не настроено"), {"profile_id": "", "model_id": ""})
            for row in available_by_role[role]:
                combo.addItem(
                    row.display_label,
                    {
                        "profile_id": row.profile_id,
                        "model_id": row.model_id,
                        "connection_id": row.connection_id,
                    },
                )
                combo.setItemData(
                    combo.count() - 1,
                    self.tr("Доступ к модели ещё не проверен.") if row.warning else "",
                    Qt.ItemDataRole.ToolTipRole,
                )
            target = current_selections[role]
            model_id = target.model_id
            if target.profile_id and not model_id:
                try:
                    model_id = self.profile_service.get_profile(target.profile_id).model
                except Exception:
                    pass
            idx = self._find_task_model_index(combo, target.profile_id, model_id)
            if idx < 0 and target.profile_id:
                combo.addItem(
                    self.tr("{model} · {profile} · сохранённый выбор (проверьте доступ)").format(
                        model=model_id or self.tr("Модель профиля не задана"),
                        profile=target.profile_id,
                    ),
                    {"profile_id": target.profile_id, "model_id": model_id},
                )
                idx = combo.count() - 1
                set_combo_item_enabled(combo, idx, False)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)
        self._refresh_common_model_combo(available_by_role)

    def _refresh_common_model_combo(self, available_by_role) -> None:
        selections = {
            (
                str((combo.currentData() or {}).get("profile_id") or ""),
                str((combo.currentData() or {}).get("model_id") or ""),
            )
            for combo in self._task_model_combos.values()
        }
        available_keys = [
            {(row.profile_id, row.model_id) for row in rows}
            for rows in available_by_role.values()
        ]
        common_keys = set.intersection(*available_keys) if available_keys else set()
        self._common_role_selections = selections
        self._common_catalog_keys = common_keys
        self._common_has_any_models = any(available_keys)
        combo = self.common_model_combo
        combo.blockSignals(True)
        try:
            clear_standard_combo_items(combo)
            combo.addItem(
                self.tr("Настроены разные модели")
                if len(selections) > 1
                else self.tr("Выберите модель для всех задач"),
                None,
            )
            first_rows = next(iter(available_by_role.values()), [])
            for row in first_rows:
                if (row.profile_id, row.model_id) not in common_keys:
                    continue
                combo.addItem(
                    row.display_label,
                    {"profile_id": row.profile_id, "model_id": row.model_id},
                )
                combo.setItemData(
                    combo.count() - 1,
                    self.tr("Доступ к модели ещё не проверен.") if row.warning else "",
                    Qt.ItemDataRole.ToolTipRole,
                )
            target = self._pending_common_model
            if target is not None or len(selections) == 1:
                profile_id, model_id = (
                    (target["profile_id"], target["model_id"])
                    if target is not None else next(iter(selections))
                )
                index = self._find_task_model_index(combo, profile_id, model_id)
                if profile_id and index < 0:
                    combo.addItem(
                        (self.tr("{model} · {profile} · выбранная модель недоступна")
                         if target is not None else
                         self.tr("{model} · {profile} · сохранённый выбор (проверьте доступ)")).format(
                            model=model_id or self.tr("Модель профиля не задана"),
                            profile=profile_id,
                        ),
                        {"profile_id": profile_id, "model_id": model_id},
                    )
                    index = combo.count() - 1
                    set_combo_item_enabled(combo, index, False)
                combo.setCurrentIndex(max(0, index))
        finally:
            combo.blockSignals(False)
        self._update_common_model_apply_enabled()

    def _on_common_model_selected(self, *_args) -> None:
        payload = self.common_model_combo.currentData()
        self._pending_common_model = dict(payload) if isinstance(payload, dict) else None
        self._update_common_model_apply_enabled()

    def _update_common_model_apply_enabled(self, *_args) -> None:
        payload = self.common_model_combo.currentData()
        key = (
            (payload.get("profile_id"), payload.get("model_id"))
            if isinstance(payload, dict) else ("", "")
        )
        applied = bool(key[0]) and self._common_role_selections == {key}
        valid = key in self._common_catalog_keys
        self.apply_common_model_btn.setEnabled(
            isinstance(payload, dict)
            and bool(payload.get("profile_id") and payload.get("model_id"))
            and combo_item_enabled(self.common_model_combo, self.common_model_combo.currentIndex())
            and valid
            and not applied
        )
        self.common_model_roles_btn.setVisible(
            self._common_has_any_models and not self._common_catalog_keys
        )
        if self._pending_common_model is not None and not valid:
            state = "invalid"
            text = self.tr("Выбранная модель недоступна для всех задач. Измените выбор или обновите подключение.")
        elif isinstance(payload, dict) and not applied:
            state = "pending"
            text = self.tr("Выбрано, не применено: {model}.").format(model=key[1])
        elif applied and valid:
            state = "applied"
            text = self.tr("Применено ко всем задачам ({count}): {model}.").format(
                count=len(self._task_model_combos), model=key[1],
            )
        elif applied:
            state = "invalid"
            text = self.tr("Сохранённая общая модель недоступна. Проверьте подключение.")
        elif not self._common_has_any_models:
            state = "empty"
            text = self.tr("Нет доступных моделей. Подключите провайдера выше или укажите модель собственного сервера.")
        elif not self._common_catalog_keys:
            state = "no_common"
            text = self.tr("Нет модели для всех задач. Доступные модели можно назначить отдельно.")
        elif len(self._common_role_selections) > 1:
            state = "mixed"
            text = self.tr("Используются отдельные модели по задачам.")
        else:
            state = "empty"
            text = self.tr("Выберите общую модель и нажмите «Применить ко всем».")
        self.common_model_status_label.setProperty("selectionState", state)
        self.common_model_status_label.setText(text)

    @user_settings_action
    def _apply_common_model_selection(self) -> None:
        if self._loading or not self.apply_common_model_btn.isEnabled():
            return
        payload = self.common_model_combo.currentData()
        profile_id, model_id = payload["profile_id"], payload["model_id"]
        roles = tuple(self._task_model_combos)
        try:
            # Recheck the role catalogs at the moment of applying the choice.
            # A provider/account refresh may have invalidated the displayed row.
            for role in roles:
                available = self.connection_service.list_available_models(
                    role=role,
                    include_advanced=self.advanced_group.isChecked(),
                )
                if not any(
                    (row.profile_id, row.model_id) == (profile_id, model_id)
                    for row in available
                ):
                    raise ValueError(self.tr("Модель больше не доступна для всех задач. Обновите подключение."))
            profile_id = self.connection_service.ensure_profile_for_id(profile_id).id
            self.profile_service.set_roles_selection(roles, profile_id, model_id)
        except Exception as exc:
            logger.exception("Failed to apply the common LLM model")
            notifications.critical(
                self,
                self.tr("Ошибка LLM"),
                self.tr("Не удалось применить общую модель.\n\n{error}").format(error=exc),
            )
        else:
            self._pending_common_model = None
            self.settings_changed.emit()
        self._refresh_profile_combos()
        self._refresh_task_model_combos()

    def _find_task_model_index(
        self,
        combo: QComboBox,
        profile_id: str,
        model_id: str,
    ) -> int:
        for index in range(combo.count()):
            payload = combo.itemData(index)
            if not isinstance(payload, dict):
                continue
            if str(payload.get("profile_id") or "") == str(profile_id or "") and str(
                payload.get("model_id") or ""
            ) == str(model_id or ""):
                return index
        return -1

    def _refresh_usage_profile_combo(self) -> None:
        current = str(self.usage_profile_combo.currentData() or "").strip()
        profiles = self.profile_service.list_profiles()
        self.usage_profile_combo.blockSignals(True)
        self.usage_profile_combo.clear()
        for profile in profiles:
            self.usage_profile_combo.addItem(
                f"{profile.label} ({profile.model})",
                profile.id,
            )
        index = self.usage_profile_combo.findData(current)
        if index < 0 and profiles:
            index = 0
        if index >= 0:
            self.usage_profile_combo.setCurrentIndex(index)
        self.usage_profile_combo.blockSignals(False)

    @user_settings_action
    def _save_connection_row(self, connection_id: str) -> None:
        row = self._connection_rows.get(connection_id)
        if row is None:
            return
        try:
            profile = self.connection_service.save_connection(
                connection_id,
                api_key=row.api_key_edit.text().strip(),
                api_base=(
                    row.endpoint_edit.text().strip()
                    if row.endpoint_edit is not None
                    else None
                ),
                refresh_models=False,
            )
            row.loaded_values.clear()
            self._refresh_connection_rows()
            self._refresh_profile_combos()
            self._refresh_task_model_combos()
            self._refresh_usage_profile_combo()
            self._ensure_default_roles(profile.id)
            self.profile_status_label.setText(
                self.tr("Подключение обновлено: {label}").format(label=profile.label)
            )
            self.profile_status_label.setStyleSheet("color: #2e7d32;")
            self._start_access_check(profile, track_profile_form=False)
            self.settings_changed.emit()
        except Exception as exc:
            row.status_label.setText(str(exc))
            row.status_label.setStyleSheet("color: #c62828;")

    @user_settings_action
    def _clear_connection_key(self, connection_id: str) -> None:
        row = self._connection_rows.get(connection_id)
        if row is None:
            return
        self.connection_service.delete_api_key(connection_id)
        row.loaded_values.pop(row.api_key_edit, None)
        row.api_key_edit.clear()
        self._refresh_connection_rows()
        self._refresh_task_model_combos()
        self._refresh_usage_summary()
        self.settings_changed.emit()

    @user_settings_action
    def _save_task_model_selection(self, role: str) -> None:
        if self._loading:
            return
        combo = self._task_model_combos.get(role)
        if combo is None:
            return
        payload = combo.currentData()
        if not isinstance(payload, dict):
            payload = {}
        profile_id = str(payload.get("profile_id") or "").strip()
        model_id = str(payload.get("model_id") or "").strip()
        try:
            if profile_id:
                profile_id = self.connection_service.ensure_profile_for_id(
                    profile_id
                ).id
            self.profile_service.set_role_selection(role, profile_id, model_id)
            self._pending_common_model = None
            self._refresh_profile_combos()
            self._refresh_task_model_combos()
            self.settings_changed.emit()
        except Exception as exc:
            logger.exception(
                "Failed to save LLM task model selection: role=%s profile_id=%s model_id=%s",
                role,
                profile_id,
                model_id,
            )
            notifications.critical(
                self,
                self.tr("Ошибка LLM"),
                self.tr(
                    "Не удалось сохранить модель для роли {role}.\n\n{error}"
                ).format(role=role, error=exc),
            )
            self._refresh_task_model_combos()

    def _load_settings(self) -> None:
        self._refresh_connection_rows()
        self._refresh_profile_combos()
        self._refresh_task_model_combos()
        if self.common_model_combo.currentData() is None and any(
            self.profile_service.get_role_profile_id(role)
            for role in self._task_model_combos
        ):
            self.task_models_group.setChecked(True)
        self._refresh_usage_profile_combo()
        if _CONFIG_AVAILABLE:
            config = get_config(self.settings_manager)
            mode_value = getattr(getattr(config, "mode", None), "value", None)
            mode = str(mode_value or "llm_only")
            if mode not in {"llm_only", "heuristic"}:
                mode = "llm_only"
            idx = self.mode_combo.findData(mode)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            self.mode_warning_label.setVisible(mode == "heuristic")
            llm = getattr(config, "llm", None)
            if llm is not None:
                self.delegate_algorithm_checkbox.setChecked(
                    bool(getattr(llm, "delegate_algorithm_selection", False))
                )
                self.cv_include_full_context_checkbox.setChecked(
                    bool(getattr(llm, "include_full_image_context", False))
                )
                self.global_generation_enabled_checkbox.setChecked(
                    bool(getattr(llm, "use_global_generation_params", False))
                )
                temp = getattr(llm, "temperature", None)
                self.global_temperature_enabled_checkbox.setChecked(temp is not None)
                if temp is not None:
                    self.global_temperature_spin.setValue(float(temp))
                max_tokens = getattr(llm, "max_tokens", None)
                self.global_max_tokens_enabled_checkbox.setChecked(
                    max_tokens is not None
                )
                if max_tokens is not None:
                    self.global_max_tokens_spin.setValue(int(max_tokens))
                self.custom_prompt_edit.setPlainText(
                    str(getattr(llm, "custom_prompt", "") or "")
                )

    def _refresh_profile_combos(self) -> None:
        profiles = self.profile_service.list_profiles()
        current_profile = str(self.profile_combo.currentData() or "")
        preserve_new_draft = self._profile_editor_is_new and self._profile_editor_is_dirty()
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for profile in profiles:
            if profile.kind != "chatgpt":
                self.profile_combo.addItem(f"{profile.label} ({profile.model})", profile.id)
        if current_profile:
            idx = self.profile_combo.findData(current_profile)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
        if preserve_new_draft:
            self.profile_combo.setCurrentIndex(-1)
        self.profile_combo.blockSignals(False)

        for role, combo in self._role_profile_combos.items():
            selected = self.profile_service.get_role_profile_id(role)
            combo.blockSignals(True)
            clear_standard_combo_items(combo)
            combo.addItem(self.tr("Не назначен"), "")
            for profile in profiles:
                if not profile.enabled:
                    continue
                if profile.kind == "chatgpt" and role not in CHATGPT_ROLES:
                    continue
                combo.addItem(f"{profile.label} ({profile.model})", profile.id)
            idx = combo.findData(selected)
            if selected and idx < 0:
                combo.addItem(self.tr("{profile} · недоступен").format(profile=selected), selected)
                idx = combo.count() - 1
                set_combo_item_enabled(combo, idx, False)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)

        if profiles and self.profile_combo.currentIndex() < 0 and not preserve_new_draft:
            self.profile_combo.setCurrentIndex(0)
        if not preserve_new_draft:
            self._on_profile_selected(preserve_dirty=True)
        self._refresh_usage_profile_combo()

    def _on_profile_selected(self, *_args, preserve_dirty: bool = False) -> None:
        profile_id = str(self.profile_combo.currentData() or "").strip()
        if not profile_id:
            self._new_profile()
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except Exception:
            return
        values = {
            self.profile_label_edit: profile.label,
            self.profile_id_edit: profile.id,
            self.profile_kind_combo: profile.kind,
            self.profile_model_edit: profile.model,
            self.profile_api_base_edit: profile.api_base or "",
            self.profile_timeout_spin: int(profile.timeout_seconds),
            self.profile_retry_spin: int(profile.retry_count),
            self.profile_enabled_checkbox: profile.enabled,
            self.profile_api_key_edit: (
                get_secret(profile_secret_key(profile.id), "") or ""
                if _SECRETS_AVAILABLE else ""
            ),
        }
        preserve_dirty = preserve_dirty and profile.id == self._profile_editor_profile_id
        for widget, value in values.items():
            if (
                preserve_dirty and widget in self._profile_editor_baseline
                and self._profile_field_value(widget) != self._profile_editor_baseline[widget]
            ):
                if self._profile_field_value(widget) == value:
                    self._profile_editor_baseline[widget] = value
                continue
            blocker = QSignalBlocker(widget)
            if isinstance(widget, QLineEdit):
                widget.setText(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            else:
                widget.setValue(value)
            self._profile_editor_baseline[widget] = value
            del blocker
        self._profile_editor_profile_id = profile.id
        self._profile_editor_is_new = False
        self._on_profile_kind_changed()
        self._refresh_usage_summary()

    @staticmethod
    def _profile_field_value(widget: QWidget):
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        return widget.value()

    def _profile_editor_fields(self) -> tuple[QWidget, ...]:
        return (
            self.profile_label_edit, self.profile_id_edit, self.profile_kind_combo,
            self.profile_model_edit, self.profile_api_base_edit, self.profile_api_key_edit,
            self.profile_timeout_spin, self.profile_retry_spin, self.profile_enabled_checkbox,
        )

    def _profile_editor_is_dirty(self) -> bool:
        return any(
            self._profile_field_value(widget) != baseline
            for widget, baseline in self._profile_editor_baseline.items()
        )

    def _accept_profile_editor_values(self, profile_id: str = "") -> None:
        self._profile_editor_baseline = {
            widget: self._profile_field_value(widget)
            for widget in self._profile_editor_fields()
        }
        self._profile_editor_profile_id = profile_id
        self._profile_editor_is_new = not bool(profile_id)

    def _on_profile_kind_changed(self, *_args) -> None:
        is_proxy = self.profile_kind_combo.currentData() == "proxy"
        self.profile_api_base_edit.setPlaceholderText(
            "http://localhost:4000"
            if is_proxy
            else self.tr("Необязательный адрес поставщика модели")
        )

    def _sync_profile_id_from_label(self) -> None:
        if self.profile_id_edit.text().strip():
            return
        self.profile_id_edit.setText(_slugify(self.profile_label_edit.text()))

    def _new_profile(self) -> None:
        blocker = QSignalBlocker(self.profile_combo)
        self.profile_combo.setCurrentIndex(-1)
        del blocker
        self.profile_label_edit.setText(self.tr("Новый профиль"))
        self.profile_id_edit.setText("")
        self.profile_kind_combo.setCurrentIndex(0)
        self.profile_model_edit.clear()
        self.profile_api_base_edit.clear()
        self.profile_api_key_edit.clear()
        self.profile_timeout_spin.setValue(60)
        self.profile_retry_spin.setValue(2)
        self.profile_enabled_checkbox.setChecked(True)
        self.profile_status_label.clear()
        self.usage_status_label.clear()
        self.usage_details_edit.clear()
        self._accept_profile_editor_values()

    def _current_profile(self) -> LLMProfile:
        label = self.profile_label_edit.text().strip() or self.tr("Профиль подключения")
        profile_id = self.profile_id_edit.text().strip() or _slugify(label)
        return LLMProfile(
            id=profile_id,
            label=label,
            kind=str(self.profile_kind_combo.currentData() or "proxy"),
            model=self.profile_model_edit.text().strip(),
            api_base=self.profile_api_base_edit.text().strip() or None,
            timeout_seconds=float(self.profile_timeout_spin.value()),
            retry_count=int(self.profile_retry_spin.value()),
            enabled=self.profile_enabled_checkbox.isChecked(),
        )

    @user_settings_action
    def _save_profile(self) -> None:
        try:
            profile = self._current_profile()
            if not profile.id or not profile.model:
                notifications.warning(
                    self,
                    self.tr("Профиль не сохранен"),
                    self.tr("Укажите ID профиля и модель."),
                )
                return
            self.profile_service.save_profile(
                profile,
                api_key=self.profile_api_key_edit.text().strip(),
            )
            self._accept_profile_editor_values(profile.id)
            self._refresh_profile_combos()
            idx = self.profile_combo.findData(profile.id)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
            self._ensure_default_roles(profile.id)
            self._refresh_connection_rows()
            self._refresh_task_model_combos()
            self.profile_status_label.setText(self.tr("Профиль сохранен"))
            self.profile_status_label.setStyleSheet("color: #2e7d32;")
            self._refresh_usage_summary()
            self.settings_changed.emit()
        except Exception as exc:
            notifications.critical(self, self.tr("Ошибка"), str(exc))

    @user_settings_action
    def _delete_profile(self) -> None:
        profile_id = str(
            self.profile_combo.currentData() or self.profile_id_edit.text() or ""
        ).strip()
        if not profile_id:
            return
        self.profile_service.delete_profile(profile_id)
        self._refresh_connection_rows()
        self._refresh_profile_combos()
        self._refresh_task_model_combos()
        self._refresh_usage_summary()
        self.settings_changed.emit()

    @user_settings_action
    def _delete_profile_key(self) -> None:
        profile_id = str(
            self.profile_combo.currentData() or self.profile_id_edit.text() or ""
        ).strip()
        if not profile_id:
            self.profile_api_key_edit.clear()
            self.profile_status_label.setText(self.tr("Ключ очищен"))
            self.profile_status_label.setStyleSheet("color: #2e7d32;")
            return
        self.profile_service.delete_api_key(profile_id)
        self.profile_api_key_edit.clear()
        self._refresh_connection_rows()
        self._refresh_task_model_combos()
        self.profile_status_label.setText(
            self.tr("Ключ удален из секретного хранилища")
        )
        self.profile_status_label.setStyleSheet("color: #2e7d32;")
        self._refresh_usage_summary()
        self.settings_changed.emit()

    def _check_current_profile(self) -> None:
        try:
            profile = self._current_profile()
            self.profile_service.save_profile(
                profile,
                api_key=self.profile_api_key_edit.text().strip(),
            )
            self._accept_profile_editor_values(profile.id)
            self._start_access_check(profile)
        except Exception as exc:
            self.profile_status_label.setText(str(exc))
            self.profile_status_label.setStyleSheet("color: #c62828;")
            self._refresh_usage_summary()

    def _refresh_usage_summary(
        self,
        *_args,
        fetch_access: bool = False,
        access_status=None,
    ) -> None:
        profile_id = str(
            self.usage_profile_combo.currentData()
            or self.profile_combo.currentData()
            or self.profile_id_edit.text()
            or ""
        ).strip()
        if not profile_id:
            self.usage_status_label.setText(
                self.tr("Выберите или сохраните профиль подключения.")
            )
            self.usage_details_edit.clear()
            return
        profile = self._profile_for_usage(profile_id)
        if access_status is None and fetch_access and profile is not None:
            self._start_access_check(profile, track_profile_form=False)
        summary = self.usage_store.summarize(profile_id=profile_id, limit=1000)
        recent = self.usage_store.tail(limit=8, profile_id=profile_id)

        account_based = profile is not None and profile.kind == "chatgpt"
        local_line = self.tr(
            "Локально: {events} запросов, {tokens} токенов, {cost}."
        ).format(
            events=summary.event_count,
            tokens=summary.total_tokens,
            cost=self.tr("лимиты аккаунта") if account_based else _format_usd(summary.cost_usd),
        )
        if profile is not None and profile.kind == "proxy":
            if access_status is not None and (
                access_status.budget or access_status.rate_limits
            ):
                proxy_line = self.tr("Proxy: лимиты и spend обновлены.")
            else:
                proxy_line = self.tr(
                    "Proxy: нажмите «Проверить доступ» или «Обновить», чтобы получить spend/budget."
                )
        elif account_based:
            proxy_line = self.tr("ChatGPT: лимиты аккаунта показаны в карточке подключения.")
        else:
            proxy_line = self.tr(
                "Direct: доступны локальные диагностические токены и cost от LiteLLM."
            )
        self.usage_status_label.setText(f"{local_line}\n{proxy_line}")

        lines = [
            self.tr("Профиль подключения: {profile_id}").format(
                profile_id=profile_id
            ),
        ]
        if profile is not None:
            lines.append(self.tr("Модель: {model}").format(model=profile.model))
            lines.append(self.tr("Тип: {kind}").format(kind=profile.kind))
        lines.extend(
            [
                "",
                self.tr("Локальная статистика, последние 1000 событий:"),
                self.tr("Запросов: {value}").format(value=summary.event_count),
                *format_usage_lines(
                    UsageSnapshot(
                        prompt_tokens=summary.prompt_tokens,
                        completion_tokens=summary.completion_tokens,
                        total_tokens=summary.total_tokens,
                        cost_usd=None if account_based else summary.cost_usd,
                        scope="profile history",
                        source="LLM usage store",
                        usage_complete=True,
                    ),
                ),
                self.tr("Ошибок: {value}").format(value=summary.error_count),
            ]
        )
        if summary.last_timestamp is not None:
            lines.append(
                self.tr("Последний запрос: {value}").format(
                    value=_format_timestamp(summary.last_timestamp)
                )
            )

        if access_status is not None:
            lines.extend(self._access_status_lines(access_status))
        if recent:
            lines.extend(["", self.tr("Последние события:")])
            for item in recent:
                lines.append(_format_usage_event(item))
        self.usage_details_edit.setPlainText("\n".join(lines))

    def _current_access_context_revision(self) -> str:
        try:
            profile = self._current_profile()
            api_key = self.profile_api_key_edit.text().strip()
        except Exception:
            return ""
        return _access_context_revision(profile, api_key)

    def _start_access_check(
        self,
        profile: LLMProfile,
        *,
        track_profile_form: bool = True,
    ) -> bool:
        if self._access_jobs.is_running:
            logger.warning(
                "LLM access check ignored because another check is active: %s",
                self._access_jobs.active_request.operation,
            )
            return False
        context_revision = (
            _access_context_revision(
                profile,
                self.profile_api_key_edit.text().strip(),
            )
            if track_profile_form
            else ""
        )

        def execute(_request, cancellation_token):
            cancellation_token.checkpoint()
            access_status = self.access_service.check_profile(profile)
            cancellation_token.checkpoint()
            return profile, access_status

        self._access_jobs.start(
            "llm_access_check",
            execute,
            context_revision=context_revision,
            timeout_seconds=max(15.0, float(profile.timeout_seconds)),
        )
        return True

    @Slot(object)
    def _on_access_job_started(self, _request) -> None:
        self.check_profile_btn.setEnabled(False)
        self.refresh_usage_btn.setEnabled(False)
        self.profile_status_label.setText(self.tr("Проверка доступа…"))
        make_secondary(self.profile_status_label)

    @Slot(object)
    def _on_access_job_finished(self, job_result: JobResult) -> None:
        if job_result.status in {JobStatus.CANCELLED, JobStatus.STALE}:
            logger.info(
                "LLM access result ignored status=%s job_id=%s",
                job_result.status.value,
                job_result.request.job_id,
            )
            return
        if job_result.status != JobStatus.SUCCEEDED:
            message = (
                job_result.error.message
                if job_result.error is not None
                else job_result.status.value
            )
            self.profile_status_label.setText(message)
            self.profile_status_label.setStyleSheet("color: #c62828;")
            self._refresh_usage_summary()
            return
        value = job_result.value
        if not isinstance(value, tuple) or len(value) != 2:
            self.profile_status_label.setText(
                self.tr("Некорректный результат фоновой задачи.")
            )
            self.profile_status_label.setStyleSheet("color: #c62828;")
            return
        profile, access_status = value
        if not isinstance(profile, LLMProfile) or not isinstance(
            access_status, LLMAccessStatus
        ):
            self.profile_status_label.setText(
                self.tr("Некорректный результат фоновой задачи.")
            )
            self.profile_status_label.setStyleSheet("color: #c62828;")
            return
        self.connection_service.record_access_status(profile, access_status)
        self._refresh_connection_rows()
        self._refresh_task_model_combos()
        if access_status.authenticated:
            models = ", ".join(access_status.allowed_models[:8])
            suffix = f"\n{models}" if models else ""
            self.profile_status_label.setText(self.tr("Доступ подтвержден") + suffix)
            self.profile_status_label.setStyleSheet("color: #2e7d32;")
        else:
            self.profile_status_label.setText(access_status.details)
            self.profile_status_label.setStyleSheet("color: #c62828;")
        self._refresh_usage_summary(access_status=access_status)

    @Slot(object)
    def _on_access_job_idle(self, _request) -> None:
        self.check_profile_btn.setEnabled(True)
        self.refresh_usage_btn.setEnabled(True)

    def _profile_for_usage(self, profile_id: str) -> Optional[LLMProfile]:
        for profile in self.profile_service.list_profiles():
            if profile.id == profile_id:
                return profile
        try:
            profile = self._current_profile()
        except Exception:
            return None
        return profile if profile.id == profile_id else None

    def _access_status_lines(self, status) -> list[str]:
        lines = ["", self.tr("Статус доступа LiteLLM:")]
        lines.append(
            self.tr("Доступ: {value}").format(
                value=(
                    self.tr("подтвержден")
                    if status.authenticated
                    else self.tr("не подтвержден")
                )
            )
        )
        if status.details:
            lines.append(self.tr("Детали: {value}").format(value=status.details))
        if status.allowed_models:
            models = ", ".join(status.allowed_models[:12])
            if len(status.allowed_models) > 12:
                models += f" (+{len(status.allowed_models) - 12})"
            lines.append(self.tr("Разрешенные модели: {value}").format(value=models))
        if status.budget:
            lines.extend(["", self.tr("Budget / spend:")])
            for key, value in sorted(status.budget.items()):
                lines.append(f"{key}: {_format_resource_value(value)}")
        if status.rate_limits:
            lines.extend(["", self.tr("Rate limits:")])
            for key, value in sorted(status.rate_limits.items()):
                lines.append(f"{key}: {_format_resource_value(value)}")
        return lines

    def _ensure_default_roles(self, profile_id: str) -> None:
        profiles = self.profile_service.list_profiles()
        fallback = profile_id or choose_first_profile(profiles)
        for role in ("cv", "test", "semantic_selection"):
            if not self.profile_service.get_role_profile_id(role) and fallback:
                self.profile_service.set_role_profile_id(role, fallback)
        if (
            self._codegen_enabled
            and not self.profile_service.get_role_profile_id("codegen")
            and fallback
        ):
            self.profile_service.set_role_profile_id("codegen", fallback)
        self._refresh_profile_combos()
        self._refresh_task_model_combos()

    @user_settings_action
    def _save_roles_if_ready(self, *_args) -> None:
        if self._loading:
            return
        for role, combo in self._role_profile_combos.items():
            if role == "codegen" and not self._codegen_enabled:
                continue
            value = str(combo.currentData() or "").strip()
            if value != self.profile_service.get_role_profile_id(role):
                self.profile_service.set_role_profile_id(role, value)
                self._pending_common_model = None
        self._refresh_task_model_combos()
        self.settings_changed.emit()

    @user_settings_action
    def _save_if_ready(self, *_args) -> None:
        if not self._loading:
            self.save_settings()

    @user_settings_action
    def _on_mode_combo_changed(self, *_args) -> None:
        is_heuristic = str(self.mode_combo.currentData() or "") == "heuristic"
        self.mode_warning_label.setVisible(is_heuristic)
        if self._loading:
            return
        if is_heuristic:
            logger.warning(
                "CV auto-tune switched to partial heuristic mode from LLM settings"
            )
            notifications.warning(
                self,
                self.tr("Эвристики реализованы частично"),
                self.tr(
                    "Эвристический auto-tune реализован частично и может давать неполные параметры. "
                    "Для основного сценария используйте VLM."
                ),
            )
        self.save_settings()

    def save_settings(self) -> None:
        if _CONFIG_AVAILABLE:
            config = get_config(self.settings_manager)
            mode_str = str(self.mode_combo.currentData() or "llm_only")
            mode_map = {
                "heuristic": TuningMode.HEURISTIC,
                "llm_only": TuningMode.LLM_ONLY,
            }
            config.mode = mode_map.get(mode_str, TuningMode.LLM_ONLY)
            config.llm.enabled = mode_str != "heuristic"
            config.llm.delegate_algorithm_selection = (
                self.delegate_algorithm_checkbox.isChecked()
            )
            config.llm.include_full_image_context = (
                self.cv_include_full_context_checkbox.isChecked()
            )
            config.llm.use_global_generation_params = (
                self.global_generation_enabled_checkbox.isChecked()
            )
            config.llm.temperature = (
                float(self.global_temperature_spin.value())
                if config.llm.use_global_generation_params
                and self.global_temperature_enabled_checkbox.isChecked()
                else None
            )
            config.llm.max_tokens = (
                int(self.global_max_tokens_spin.value())
                if config.llm.use_global_generation_params
                and self.global_max_tokens_enabled_checkbox.isChecked()
                else None
            )
            config.llm.custom_prompt = (
                self.custom_prompt_edit.toPlainText().strip() or None
            )
            set_config(config, settings_manager=self.settings_manager)
        self._save_roles_if_ready()

    def refresh_from_external_config(self) -> None:
        was_loading = self._loading
        self._loading = True
        try:
            self._load_settings()
        finally:
            self._loading = was_loading

    def _open_test_window(self) -> None:
        try:
            from llm.ui.llm_test_window import LLMTestWindow

            self._test_window = LLMTestWindow(self, self)
            self._test_window.show()
        except Exception as exc:
            notifications.warning(self, self.tr("Ошибка"), str(exc))

    def retranslate_ui(self) -> None:
        self.chatgpt_card.retranslate_ui()
        self.mode_group.setTitle(self.tr("Режим автоподбора"))
        self.mode_combo_label.setText(self.tr("Подбор параметров:"))
        vlm_index = self.mode_combo.findData("llm_only")
        if vlm_index >= 0:
            self.mode_combo.setItemText(vlm_index, self.tr("VLM"))
        heuristic_index = self.mode_combo.findData("heuristic")
        if heuristic_index >= 0:
            self.mode_combo.setItemText(
                heuristic_index,
                self.tr("Эвристики (частично)"),
            )
        self.mode_warning_label.setText(
            self.tr(
                "Эвристический auto-tune реализован частично и может давать неполные параметры."
            )
        )
        self.providers_group.setTitle(self.tr("Подключения к моделям"))
        self.common_model_group.setTitle(self.tr("Модель для всех задач"))
        self.common_model_label.setText(self.tr("Общая модель:"))
        self.common_model_combo.setAccessibleName(self.common_model_label.text())
        self.apply_common_model_btn.setText(self.tr("Применить ко всем"))
        self.common_model_roles_btn.setText(self.tr("Назначить модели отдельно"))
        self.common_model_hint_label.setText(self._common_model_hint())
        self.task_models_group.setTitle(self.tr("Отдельные модели по задачам"))
        self.profile_group.setTitle(self.tr("Профили подключения LiteLLM"))
        self.usage_group.setTitle(self.tr("Потребление и лимиты"))
        self.roles_group.setTitle(
            self.tr("Профили подключения по назначению модели")
        )
        self.advanced_group.setTitle(self.tr("Расширенные настройки LiteLLM"))
        self.prompt_group.setTitle(self.tr("Кастомный CV-промпт"))
        self.task_models_hint_label.setText(self._task_models_hint())
        for role, text in self._model_role_labels().items():
            for labels, combos in ((self._task_model_labels, self._task_model_combos),
                                   (self._role_profile_labels, self._role_profile_combos)):
                if role in labels:
                    labels[role].setText(text)
                    combos[role].setAccessibleName(text)
        self._refresh_task_model_combos()
        self.refresh_usage_btn.setText(self.tr("Обновить"))
        self.usage_details_edit.setPlaceholderText(
            self.tr("Выберите профиль и нажмите «Обновить», чтобы увидеть запросы, ошибки и лимиты.")
        )
        for row in self._connection_rows.values():
            row.clear_btn.setText(self.tr("Очистить"))
            row.save_btn.setToolTip(self.tr("Сохранить введённые данные подключения и проверить доступ и каталог моделей."))
            if row.edit_model_btn is not None:
                row.edit_model_btn.setText(self.tr("Указать модель…"))
                row.edit_model_btn.setAccessibleName(
                    self.tr("{provider}: указать модель").format(provider=row.definition.label)
                )
            if not row.definition.api_key_required:
                row.api_key_edit.setPlaceholderText(self.tr("Ключ (необязательно)"))
                row.api_key_edit.setAccessibleName(
                    self.tr("{provider}: ключ (необязательно)").format(provider=row.definition.label)
                )
        self._refresh_connection_rows()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


def _format_usd(value: float | int | None) -> str:
    try:
        amount = float(value or 0.0)
    except Exception:
        amount = 0.0
    if amount == 0:
        return "$0"
    return f"${amount:.6f}"


def _format_timestamp(value: float | int | None) -> str:
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _format_usage_event(item: dict[str, Any]) -> str:
    timestamp = _format_timestamp(item.get("timestamp"))
    feature = str(item.get("feature") or "-")
    status = str(item.get("status") or "-")
    tokens = str(item.get("total_tokens") or 0)
    cost = _format_usd(item["cost_usd"]) if item.get("cost_usd") is not None else "—"
    model = str(item.get("model") or "-")
    return f"{timestamp} | {feature} | {model} | {status} | {tokens} tokens | {cost}"


def _format_resource_value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, dict):
        return ", ".join(
            f"{key}={_format_resource_value(val)}" for key, val in value.items()
        )
    if isinstance(value, (list, tuple)):
        return ", ".join(_format_resource_value(item) for item in value)
    return str(value)


def _slugify(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "-", str(value or "").strip().lower())
    normalized = normalized.strip("-")
    return normalized or "llm-profile"


def _access_context_revision(profile: LLMProfile, api_key: str) -> str:
    payload = {
        "profile_id": profile.id,
        "kind": profile.kind,
        "model": profile.model,
        "api_base": profile.api_base or "",
        "timeout_seconds": profile.timeout_seconds,
        "retry_count": profile.retry_count,
        "enabled": profile.enabled,
        "api_key_sha256": hashlib.sha256(
            str(api_key or "").encode("utf-8")
        ).hexdigest(),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
