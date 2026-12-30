"""
Tab for configuring interaction with the IDE
"""

from ui_common import notifications

import os
import sys
import json
import logging
import subprocess
import time
from dataclasses import dataclass
from types import SimpleNamespace
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QComboBox,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QScrollArea,
    QSizePolicy,
    QLineEdit,
    QMessageBox,
)
from PySide6.QtCore import (
    Qt,
    Signal,
    QEvent,
    QCoreApplication,
    QSignalBlocker,
    QTimer,
)

from gui.base_tab import BaseTab
from settings_modules.history_ui_actions import user_settings_action
from gui.ide_interaction_view_model import (
    IdeInteractionSettingsViewModel,
    persist_bridge_extension_consent,
)
from gui.settings_injection import require_settings_manager
from ide_interaction.agent_handoff_v2.targets import agent_ide_targets
from ide_interaction.settings_access import IDE_SETTINGS
from optional_features.codegen import is_codegen_mode_available
from llm.core.adapters.codegen import get_codegen_status
from llm.ui.codegen_connection import CodegenConnectionDialog, codegen_connection_help
from ui_common.information_popover import InformationButton
from ui_common.palette import make_secondary
from ui_common.scroll_area import install_scroll_area_content_guard
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl

# Logging setup
logger = logging.getLogger(__name__)


def _numeric_ms_param(
    name: str,
    label: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
    step: int,
    help_text: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        label=label,
        kind="int",
        default=default,
        min_value=minimum,
        max_value=maximum,
        step=step,
        suffix=" ms",
        help=help_text,
    )


def _numeric_int_param(
    name: str,
    label: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
    step: int,
    help_text: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        label=label,
        kind="int",
        default=default,
        min_value=minimum,
        max_value=maximum,
        step=step,
        help=help_text,
    )


class IdeInteractionTab(BaseTab):
    """Tab for configuring interaction with the IDE"""

    llm_settings_requested = Signal()

    def __init__(self, settings_manager=None, parent=None):
        settings_manager = require_settings_manager(
            settings_manager,
            owner="IdeInteractionTab",
        )
        super().__init__(parent, settings_manager=settings_manager)

        # Variable initialization
        self.settings_manager = settings_manager
        self._view_model = IdeInteractionSettingsViewModel.load(self.settings_manager)
        self._codegen_mode_available = is_codegen_mode_available()
        self._signals_connected = False
        self._codegen_connection_dialog = None
        self._codegen_choice_combo = None
        self._editor_groups = {}
        self._logged_code_mode_entries = False
        self._codex_vscode_test_countdown_deadline: float | None = None
        self._codex_vscode_test_pending_delay_ms: int | None = None
        self._sync_public_state_from_view_model()

        # Initialize the UI
        self.setup_ui()

    def setup_ui(self):
        """Interface setup"""
        # Use self.layout from BaseTab
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # A separate target only for new canvas areas/ROI.
        self.ide_group = QGroupBox(self.tr("Новые области: целевая IDE"))
        ide_layout = QVBoxLayout()

        # Create the widgets for choosing the IDE
        self.ide_label = QLabel(self.tr("Куда передавать новые области:"))
        self.ide_combo = QComboBox()
        self.ide_combo.setObjectName("selectionIdeCombo")
        for target in agent_ide_targets():
            if target.selection_supported:
                self.ide_combo.addItem(target.display_name, target.target_id)
                if target.target_id == "codegen":
                    self.ide_combo.setItemData(self.ide_combo.count() - 1, codegen_connection_help(), Qt.ItemDataRole.ToolTipRole)

        # Add the widgets to the layout
        ide_layout.addWidget(self.ide_label)
        ide_layout.addWidget(self.ide_combo)

        # "Code and IDE" section button
        self.setup_ide_button = QPushButton(
            self.tr("Открыть / настроить целевую IDE для новых областей")
        )
        self.setup_ide_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        ide_layout.addWidget(self.setup_ide_button)

        # Set the layout for the group
        self.ide_group.setLayout(ide_layout)

        # Data sending settings group
        self.send_group = QGroupBox(self.tr("Автопередача новых областей"))
        send_layout = QVBoxLayout()

        # Checkbox for enabling/disabling sending to the IDE
        self.send_to_ide_checkbox = QCheckBox(
            self.tr("Передавать каждую новую область после голосового описания")
        )
        self.send_to_ide_checkbox.setChecked(self.send_to_ide_enabled)
        self.send_to_ide_hint_label = QLabel()
        self.send_to_ide_hint_label.setWordWrap(True)
        make_secondary(self.send_to_ide_hint_label)
        self._update_selection_handoff_hint()

        # Add the widgets to the layout
        send_layout.addWidget(self.send_to_ide_checkbox)
        send_layout.addWidget(self.send_to_ide_hint_label)

        # Set the layout for the group
        self.send_group.setLayout(send_layout)

        mode_layout = QHBoxLayout()
        self.code_mode_label = QLabel(self.tr("Редактор кода:"))
        self.code_mode_combo = QComboBox()
        self.code_mode_combo.setObjectName("codeModeCombo")
        self._populate_code_mode_combo(self.code_mode)
        mode_layout.addWidget(self.code_mode_label)
        mode_layout.addWidget(self.code_mode_combo)
        mode_layout.addStretch()
        content_layout.addLayout(mode_layout)

        self.agent_handoff_group = QGroupBox(
            self.tr("Передача проекта агентам")
        )
        agent_handoff_layout = QVBoxLayout()
        self.project_file_policy_label = QLabel(self.tr("Файлы проекта при передаче:"))
        from ide_interaction.project_handoff_choice import ProjectFilePolicyWidget
        self.project_file_policy_editor = ProjectFilePolicyWidget()
        self.ask_project_file_policy_checkbox = QCheckBox(self.tr("Спрашивать перед каждой передачей"))
        self.ask_project_file_policy_checkbox.setObjectName("askProjectHandoffFilePolicyCheckbox")
        agent_handoff_layout.addWidget(self.project_file_policy_label)
        agent_handoff_layout.addWidget(self.project_file_policy_editor)
        agent_handoff_layout.addWidget(self.ask_project_file_policy_checkbox)
        self.agent_handoff_info = InformationButton(self.agent_handoff_group)
        self.agent_handoff_info.setObjectName("ideProjectHandoffInformation")
        self.projection_strategy_label = QLabel(
            self.tr("Экспериментальная компоновка данных по умолчанию:")
        )
        self.projection_strategy_combo = QComboBox()
        self.projection_strategy_combo.addItem(
            self.tr("Минимальный контракт"),
            "minimal_contract",
        )
        self.projection_strategy_combo.addItem(
            self.tr("Индексированный пакет (рекомендуется)"),
            "indexed_bundle",
        )
        self.projection_strategy_combo.addItem(
            self.tr("Контекстные ресурсы"),
            "contextual_resources",
        )
        self.projection_strategy_combo.setToolTip(
            self.tr(
                "Меняет только объём и стартовую доступность ресурсов. "
                "Исходный проект, идентичность задачи, правила записи и хеши "
                "остаются неизменными."
            )
        )
        # The information button belongs to its caption, not to the far
        # edge of the group.
        # Without a stretch factor a word-wrapped caption is laid out at its
        # narrow wrapped width; the one-line caption fits every page width.
        projection_heading = QHBoxLayout()
        projection_heading.addWidget(self.projection_strategy_label)
        projection_heading.addWidget(self.agent_handoff_info)
        projection_heading.addStretch(1)
        agent_handoff_layout.addLayout(projection_heading)
        agent_handoff_layout.addWidget(self.projection_strategy_combo)
        self.retention_settled_days_label = QLabel(
            self.tr("Хранить завершённые передачи, дней:")
        )
        self.retention_settled_days_control = NumericParamControl(
            _numeric_int_param(
                "agent_handoff_retention_settled_age_days",
                self.tr("Срок хранения завершённых передач"),
                default=30,
                minimum=1,
                maximum=3650,
                step=1,
                help_text=self.tr(
                    "Активные задачи не удаляются независимо от этого срока."
                ),
            ),
            self._view_model.retention_settled_age_days,
            self,
        )
        self.retention_delivery_count_label = QLabel(
            self.tr("Максимум завершённых передач на рабочую папку:")
        )
        self.retention_delivery_count_control = NumericParamControl(
            _numeric_int_param(
                "agent_handoff_retention_max_deliveries_per_workspace",
                self.tr("Лимит завершённых передач"),
                default=100,
                minimum=1,
                maximum=10_000,
                step=10,
            ),
            self._view_model.retention_max_deliveries_per_workspace,
            self,
        )
        self.retention_workspace_mib_label = QLabel(
            self.tr("Лимит данных передачи на рабочую папку, МиБ:")
        )
        self.retention_workspace_mib_control = NumericParamControl(
            _numeric_int_param(
                "agent_handoff_retention_max_workspace_mib",
                self.tr("Лимит данных передачи"),
                default=1024,
                minimum=16,
                maximum=102_400,
                step=64,
            ),
            self._view_model.retention_max_workspace_mib,
            self,
        )
        self.retention_generation_days_label = QLabel(
            self.tr("Хранить неиспользуемые поколения, дней:")
        )
        self.retention_generation_days_control = NumericParamControl(
            _numeric_int_param(
                "agent_handoff_retention_generation_age_days",
                self.tr("Срок хранения поколений"),
                default=30,
                minimum=1,
                maximum=3650,
                step=1,
            ),
            self._view_model.retention_generation_age_days,
            self,
        )
        self.retention_generation_count_label = QLabel(
            self.tr("Максимум поколений снимка на проект:")
        )
        self.retention_generation_count_control = NumericParamControl(
            _numeric_int_param(
                "agent_handoff_retention_max_generations_per_project",
                self.tr("Лимит поколений снимка"),
                default=20,
                minimum=1,
                maximum=10_000,
                step=5,
            ),
            self._view_model.retention_max_generations_per_project,
            self,
        )
        # One form keeps the five limits in a single column of fields; separate
        # rows placed every field right after its own caption.
        retention_form = QFormLayout()
        agent_handoff_layout.addLayout(retention_form)
        for label, control in (
            (
                self.retention_settled_days_label,
                self.retention_settled_days_control,
            ),
            (
                self.retention_delivery_count_label,
                self.retention_delivery_count_control,
            ),
            (
                self.retention_workspace_mib_label,
                self.retention_workspace_mib_control,
            ),
            (
                self.retention_generation_days_label,
                self.retention_generation_days_control,
            ),
            (
                self.retention_generation_count_label,
                self.retention_generation_count_control,
            ),
        ):
            retention_form.addRow(label, control)
        self.retention_background_checkbox = QCheckBox(
            self.tr("Очищать устаревшие данные передачи в фоне")
        )
        self.retention_background_checkbox.setChecked(
            self._view_model.retention_background_enabled
        )
        self.retention_cleanup_button = QPushButton(
            self.tr("Предпросмотр и очистка данных передачи…")
        )
        self.retention_cleanup_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        agent_handoff_layout.addWidget(self.retention_background_checkbox)
        agent_handoff_layout.addWidget(self.retention_cleanup_button)
        self.agent_handoff_group.setLayout(agent_handoff_layout)
        content_layout.addWidget(self.agent_handoff_group)

        # PearAI settings group
        self.pearai_group = QGroupBox(self.tr("Интеграция PearAI"))
        pearai_layout = QVBoxLayout()
        # One form: the path fields start on one line whatever the length of
        # their captions. Row layouts are added empty, then filled.
        pearai_form = QFormLayout()
        pearai_layout.addLayout(pearai_form)

        self.pearai_exec_label = QLabel(self.tr("Путь к PearAI:"))
        self.pearai_exec_edit = QLineEdit(self._view_model.pearai_executable_path)
        self.pearai_exec_browse_btn = QPushButton(self.tr("Обзор..."))
        self.pearai_exec_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        pearai_exec_layout = QHBoxLayout()
        pearai_form.addRow(self.pearai_exec_label, pearai_exec_layout)
        pearai_exec_layout.addWidget(self.pearai_exec_edit)
        pearai_exec_layout.addWidget(self.pearai_exec_browse_btn)

        self.pearai_workspace_label = QLabel(self.tr("Рабочая папка:"))
        self.pearai_workspace_edit = QLineEdit(self._view_model.pearai_workspace)
        self.pearai_workspace_browse_btn = QPushButton(self.tr("Обзор..."))
        self.pearai_workspace_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        pearai_workspace_layout = QHBoxLayout()
        pearai_form.addRow(self.pearai_workspace_label, pearai_workspace_layout)
        pearai_workspace_layout.addWidget(self.pearai_workspace_edit)
        pearai_workspace_layout.addWidget(self.pearai_workspace_browse_btn)

        self.pearai_args_label = QLabel(self.tr("Доп. аргументы:"))
        self.pearai_args_edit = QLineEdit(self._view_model.pearai_extra_args)
        pearai_form.addRow(self.pearai_args_label, self.pearai_args_edit)

        self.pearai_consent_button = QPushButton(self.tr("Изменить согласие расширения"))
        self.pearai_consent_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        pearai_layout.addWidget(self.pearai_consent_button)

        self.pearai_group.setLayout(pearai_layout)

        # Codex VS Code settings group
        self.codex_vscode_group = QGroupBox(self.tr("Интеграция Codex VS Code"))
        codex_vscode_layout = QVBoxLayout()
        codex_vscode_form = QFormLayout()
        codex_vscode_layout.addLayout(codex_vscode_form)

        self.codex_vscode_exec_label = QLabel(self.tr("Путь к VS Code:"))
        self.codex_vscode_exec_edit = QLineEdit(
            self._view_model.codex_vscode_executable_path
        )
        self.codex_vscode_exec_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codex_vscode_exec_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        codex_vscode_exec_layout = QHBoxLayout()
        codex_vscode_form.addRow(self.codex_vscode_exec_label, codex_vscode_exec_layout)
        codex_vscode_exec_layout.addWidget(self.codex_vscode_exec_edit)
        codex_vscode_exec_layout.addWidget(self.codex_vscode_exec_browse_btn)

        self.codex_vscode_workspace_label = QLabel(self.tr("Рабочая папка:"))
        self.codex_vscode_workspace_edit = QLineEdit(
            self._view_model.codex_vscode_workspace
        )
        self.codex_vscode_workspace_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codex_vscode_workspace_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        codex_vscode_workspace_layout = QHBoxLayout()
        codex_vscode_form.addRow(self.codex_vscode_workspace_label, codex_vscode_workspace_layout)
        codex_vscode_workspace_layout.addWidget(self.codex_vscode_workspace_edit)
        codex_vscode_workspace_layout.addWidget(
            self.codex_vscode_workspace_browse_btn
        )

        self.codex_vscode_args_label = QLabel(self.tr("Доп. аргументы:"))
        self.codex_vscode_args_edit = QLineEdit(self._view_model.codex_vscode_extra_args)
        codex_vscode_form.addRow(self.codex_vscode_args_label, self.codex_vscode_args_edit)

        self.codex_vscode_fixed_delay_label = QLabel(
            self.tr("Пауза перед прикреплением файлов:")
        )
        self.codex_vscode_fixed_delay_control = NumericParamControl(
            _numeric_ms_param(
                "codex_vscode_readiness_fixed_delay_ms",
                self.tr("Пауза перед прикреплением файлов"),
                default=5000,
                minimum=0,
                maximum=60000,
                step=250,
                help_text=self.tr(
                    "Время ожидания после открытия Codex sidebar перед добавлением "
                    "файлов. Send выполняется вручную в Codex."
                ),
            ),
            self._view_model.codex_vscode_readiness_fixed_delay_ms,
            self,
        )
        codex_vscode_form.addRow(
            self.codex_vscode_fixed_delay_label,
            self.codex_vscode_fixed_delay_control,
        )

        self.codex_vscode_consent_button = QPushButton(
            self.tr("Изменить согласие расширения")
        )
        self.codex_vscode_consent_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        codex_vscode_layout.addWidget(self.codex_vscode_consent_button)

        self.codex_vscode_group.setLayout(codex_vscode_layout)

        # Screph Code settings group
        self.codegen_group = QGroupBox(self.tr("Интеграция Screph Code"))
        codegen_layout = QVBoxLayout()
        codegen_form = QFormLayout()
        codegen_layout.addLayout(codegen_form)

        self.codegen_project_label = QLabel(self.tr("Папка проектов:"))
        self.codegen_project_edit = QLineEdit(self._view_model.codegen_project_dir)
        self.codegen_project_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codegen_project_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        codegen_project_layout = QHBoxLayout()
        codegen_form.addRow(self.codegen_project_label, codegen_project_layout)
        codegen_project_layout.addWidget(self.codegen_project_edit)
        codegen_project_layout.addWidget(self.codegen_project_browse_btn)

        self.codegen_output_label = QLabel(self.tr("Выходная папка:"))
        self.codegen_output_edit = QLineEdit(self._view_model.codegen_output_dir)
        self.codegen_output_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codegen_output_browse_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        codegen_output_layout = QHBoxLayout()
        codegen_form.addRow(self.codegen_output_label, codegen_output_layout)
        codegen_output_layout.addWidget(self.codegen_output_edit)
        codegen_output_layout.addWidget(self.codegen_output_browse_btn)

        self.codegen_group.setLayout(codegen_layout)

        # Group for testing
        self.test_group = QGroupBox(self.tr("Проверка редактора кода"))
        test_layout = QVBoxLayout()

        # Button for testing the sending
        test_action_layout = QHBoxLayout()
        self.test_send_button = QPushButton(
            self.tr("Протестировать редактор кода")
        )
        self.test_send_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        test_action_layout.addWidget(self.test_send_button)
        self.codex_vscode_test_countdown_label = QLabel()
        self.codex_vscode_test_countdown_label.setTextFormat(
            Qt.TextFormat.PlainText
        )
        self.codex_vscode_test_countdown_label.setMinimumWidth(180)
        self.codex_vscode_test_countdown_label.setVisible(False)
        test_action_layout.addWidget(self.codex_vscode_test_countdown_label)
        test_action_layout.addStretch(1)
        test_layout.addLayout(test_action_layout)

        self.codex_vscode_test_countdown_timer = QTimer(self)
        self.codex_vscode_test_countdown_timer.setInterval(250)
        self.codex_vscode_test_countdown_timer.timeout.connect(
            self._update_codex_vscode_test_countdown_label
        )

        # Set the layout for the group
        self.test_group.setLayout(test_layout)

        from llm.ui.codex_connection import CodexConnectionCard
        from runtime.qt_jobs import QtJobController
        self.codex_cli_group = QGroupBox(self.tr("Codex: Screph или Desktop"), self)
        codex_cli_layout = QVBoxLayout(self.codex_cli_group)
        self.codex_cli_account = CodexConnectionCard(self.settings_manager, self.codex_cli_group)
        codex_cli_layout.addWidget(self.codex_cli_account)
        from llm.ui.codex_model_picker import CodexCodingModelPicker
        self.codex_cli_model = CodexCodingModelPicker(self.settings_manager, self)
        self.codex_cli_account.connection_changed.connect(self.codex_cli_model.refresh)
        self.codex_cli_account.source_selected.connect(self.codex_cli_model.refresh)
        codex_cli_layout.addWidget(self.codex_cli_model)
        self.codex_cli_open_button = QPushButton(self.tr("Открыть Codex в папке…"))
        self.codex_cli_resume_button = QPushButton(self.tr("Продолжить в Codex…"))
        codex_cli_layout.addWidget(self.codex_cli_open_button)
        codex_cli_layout.addWidget(self.codex_cli_resume_button)
        self._codex_cli_jobs = QtJobController(self)
        self._codex_cli_jobs.finished.connect(self._codex_cli_launch_finished)
        self.codex_cli_open_button.clicked.connect(lambda: self._open_codex_cli(resume=False))
        self.codex_cli_resume_button.clicked.connect(lambda: self._open_codex_cli(resume=True))
        self._editor_groups = {
            "codex_cli": self.codex_cli_group,
            "pearai": self.pearai_group,
            "codex_vscode": self.codex_vscode_group,
            "codegen": self.codegen_group,
        }

        # Add the groups to the content layout
        content_layout.addWidget(self.codegen_group)
        content_layout.addWidget(self.ide_group)
        content_layout.addWidget(self.pearai_group)
        content_layout.addWidget(self.codex_vscode_group)
        content_layout.addWidget(self.codex_cli_group)
        content_layout.addWidget(self.send_group)
        content_layout.addWidget(self.test_group)

        # Add a stretching widget
        content_layout.addStretch(1)

        # Finish the scroll area
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        self.layout.addWidget(scroll)

        self._apply_view_model_to_widgets()
        self.retranslate_ui()
        self.connect_signals()
        self._update_editor_settings_visibility()
        self._update_codex_vscode_test_countdown_visibility()

    def _sync_public_state_from_view_model(self) -> None:
        self.selected_ide = self._view_model.selected_ide
        self.send_to_ide_enabled = self._view_model.send_to_ide_enabled
        self.code_mode = self._view_model.code_mode

    def _current_code_mode(self) -> str:
        if not hasattr(self, "code_mode_combo"):
            return self.code_mode
        combo_index = self.code_mode_combo.currentIndex()
        combo_mode = self.code_mode_combo.itemData(combo_index)
        if combo_mode:
            return str(combo_mode)
        combo_text = self.code_mode_combo.currentText()
        if combo_text:
            return combo_text.strip().lower()
        return self.code_mode

    def _build_view_model_from_widgets(
        self, *, refresh_preferences: bool = True
    ) -> IdeInteractionSettingsViewModel:
        # Export and agent projections need the latest choice from the handoff dialog.
        current_preferences = (
            self._view_model.with_current_project_preferences(self.settings_manager)
            if refresh_preferences else self._view_model
        )
        return self._view_model.from_widget_values(
            selected_ide=self.ide_combo.currentData() or self.selected_ide,
            send_to_ide_enabled=self.send_to_ide_checkbox.isChecked(),
            project_file_policy=current_preferences.project_file_policy,
            ask_project_file_policy=current_preferences.ask_project_file_policy,
            default_projection_strategy=(
                self.projection_strategy_combo.currentData()
                or self._view_model.default_projection_strategy
            ),
            retention_settled_age_days=int(
                self.retention_settled_days_control.value()
            ),
            retention_max_deliveries_per_workspace=int(
                self.retention_delivery_count_control.value()
            ),
            retention_max_workspace_mib=int(
                self.retention_workspace_mib_control.value()
            ),
            retention_generation_age_days=int(
                self.retention_generation_days_control.value()
            ),
            retention_max_generations_per_project=int(
                self.retention_generation_count_control.value()
            ),
            retention_background_enabled=(
                self.retention_background_checkbox.isChecked()
            ),
            code_mode=self._current_code_mode(),
            pearai_executable_path=self.pearai_exec_edit.text(),
            pearai_workspace=self.pearai_workspace_edit.text(),
            pearai_extra_args=self.pearai_args_edit.text(),
            codex_vscode_executable_path=self.codex_vscode_exec_edit.text(),
            codex_vscode_workspace=self.codex_vscode_workspace_edit.text(),
            codex_vscode_extra_args=self.codex_vscode_args_edit.text(),
            codex_vscode_readiness_strategy="fixed_delay",
            codex_vscode_readiness_fixed_delay_ms=int(
                self.codex_vscode_fixed_delay_control.value()
            ),
            codegen_project_dir=self.codegen_project_edit.text(),
            codegen_output_dir=self.codegen_output_edit.text(),
        )

    def _persist_view_model_from_widgets(self, *, refresh_preferences: bool = False) -> bool:
        previous = self._view_model
        self._view_model = self._build_view_model_from_widgets(
            refresh_preferences=refresh_preferences
        )
        self._sync_public_state_from_view_model()
        return self._view_model.persist(self.settings_manager, previous=previous)

    def _apply_view_model_to_widgets(self) -> None:
        blockers = [
            QSignalBlocker(self.ide_combo),
            QSignalBlocker(self.send_to_ide_checkbox),
            QSignalBlocker(self.code_mode_combo),
            QSignalBlocker(self.projection_strategy_combo),
            QSignalBlocker(self.project_file_policy_editor),
            QSignalBlocker(self.ask_project_file_policy_checkbox),
            QSignalBlocker(self.retention_settled_days_control),
            QSignalBlocker(self.retention_delivery_count_control),
            QSignalBlocker(self.retention_workspace_mib_control),
            QSignalBlocker(self.retention_generation_days_control),
            QSignalBlocker(self.retention_generation_count_control),
            QSignalBlocker(self.retention_background_checkbox),
            QSignalBlocker(self.pearai_exec_edit),
            QSignalBlocker(self.pearai_workspace_edit),
            QSignalBlocker(self.pearai_args_edit),
            QSignalBlocker(self.codex_vscode_exec_edit),
            QSignalBlocker(self.codex_vscode_workspace_edit),
            QSignalBlocker(self.codex_vscode_args_edit),
            QSignalBlocker(self.codex_vscode_fixed_delay_control),
            QSignalBlocker(self.codegen_project_edit),
            QSignalBlocker(self.codegen_output_edit),
        ]

        ide_index = self.ide_combo.findData(self._view_model.selected_ide)
        if ide_index >= 0:
            self.ide_combo.setCurrentIndex(ide_index)
        self.send_to_ide_checkbox.setChecked(self._view_model.send_to_ide_enabled)
        self._populate_code_mode_combo(self._view_model.code_mode)
        self.project_file_policy_editor.set_policy(self._view_model.project_file_policy)
        self.ask_project_file_policy_checkbox.setChecked(self._view_model.ask_project_file_policy)
        strategy_index = self.projection_strategy_combo.findData(
            self._view_model.default_projection_strategy
        )
        if strategy_index >= 0:
            self.projection_strategy_combo.setCurrentIndex(strategy_index)
        self.retention_settled_days_control.set_value(
            self._view_model.retention_settled_age_days
        )
        self.retention_delivery_count_control.set_value(
            self._view_model.retention_max_deliveries_per_workspace
        )
        self.retention_workspace_mib_control.set_value(
            self._view_model.retention_max_workspace_mib
        )
        self.retention_generation_days_control.set_value(
            self._view_model.retention_generation_age_days
        )
        self.retention_generation_count_control.set_value(
            self._view_model.retention_max_generations_per_project
        )
        self.retention_background_checkbox.setChecked(
            self._view_model.retention_background_enabled
        )
        self.pearai_exec_edit.setText(self._view_model.pearai_executable_path)
        self.pearai_workspace_edit.setText(self._view_model.pearai_workspace)
        self.pearai_args_edit.setText(self._view_model.pearai_extra_args)
        self.codex_vscode_exec_edit.setText(
            self._view_model.codex_vscode_executable_path
        )
        self.codex_vscode_workspace_edit.setText(self._view_model.codex_vscode_workspace)
        self.codex_vscode_args_edit.setText(self._view_model.codex_vscode_extra_args)
        self.codex_vscode_fixed_delay_control.set_value(
            self._view_model.codex_vscode_readiness_fixed_delay_ms
        )
        self.codegen_project_edit.setText(self._view_model.codegen_project_dir)
        self.codegen_output_edit.setText(self._view_model.codegen_output_dir)

        del blockers
        # Use the displayed values as the baseline, including any widget normalization.
        self._view_model = self._build_view_model_from_widgets(refresh_preferences=False)
        self._sync_public_state_from_view_model()
        self._update_editor_settings_visibility()
        self._update_codex_vscode_readiness_visibility()

    def _current_codex_vscode_readiness_strategy(self) -> str:
        return "fixed_delay"

    def _set_widgets_visible(self, widgets: tuple[QWidget, ...], visible: bool) -> None:
        for widget in widgets:
            widget.setVisible(visible)

    def _set_tooltip(self, tooltip: str, *widgets: QWidget) -> None:
        for widget in widgets:
            widget.setToolTip(tooltip)
            if hasattr(widget, "primary_widget"):
                try:
                    widget.primary_widget().setToolTip(tooltip)
                except Exception:
                    pass

    def _apply_codex_vscode_tooltips(self) -> None:
        if not hasattr(self, "codex_vscode_group"):
            return
        self._set_tooltip(
            self.tr(
                "Путь к Code.exe или code.cmd. Если оставить пустым, Screph "
                "попробует найти установленный VS Code."
            ),
            self.codex_vscode_exec_label,
            self.codex_vscode_exec_edit,
            self.codex_vscode_exec_browse_btn,
        )
        self._set_tooltip(
            self.tr(
                "Workspace, где Screph создает codex_artifacts/requests и где "
                "bridge-extension слушает pending request-файлы."
            ),
            self.codex_vscode_workspace_label,
            self.codex_vscode_workspace_edit,
            self.codex_vscode_workspace_browse_btn,
        )
        self._set_tooltip(
            self.tr(
                "Дополнительные аргументы запуска VS Code. --reuse-window будет "
                "удален, потому что Codex bridge должен открываться в отдельном окне."
            ),
            self.codex_vscode_args_label,
            self.codex_vscode_args_edit,
        )
        self._set_tooltip(
            self.tr(
                "Пауза после открытия Codex sidebar перед прикреплением файлов "
                "из pending request. Затем bridge копирует prompt; вставка и "
                "отправка в Codex выполняются пользователем явно."
            ),
            self.codex_vscode_fixed_delay_label,
            self.codex_vscode_fixed_delay_control,
        )
        self._set_tooltip(
            self.tr(
                "Открывает диалог согласия на установку локального Screph Codex "
                "Bridge extension в VS Code."
            ),
            self.codex_vscode_consent_button,
        )

    def _update_codex_vscode_readiness_visibility(self) -> None:
        if not hasattr(self, "codex_vscode_fixed_delay_control"):
            return
        self._set_widgets_visible(
            (
                self.codex_vscode_fixed_delay_label,
                self.codex_vscode_fixed_delay_control,
            ),
            True,
        )
        self._update_codex_vscode_test_countdown_visibility()
        self._apply_codex_vscode_tooltips()

    @user_settings_action
    def on_codex_vscode_readiness_strategy_changed(self, *_args) -> None:
        self._update_codex_vscode_readiness_visibility()
        self._sync_codex_vscode_settings_to_manager()

    def _codex_vscode_fixed_delay_test_countdown_enabled(self) -> bool:
        return self._current_code_mode() == "codex_vscode"

    def _codex_vscode_fixed_delay_ms(self) -> int:
        if not hasattr(self, "codex_vscode_fixed_delay_control"):
            return 0
        try:
            return max(0, int(self.codex_vscode_fixed_delay_control.value()))
        except Exception:
            return 0

    def _format_codex_vscode_countdown_seconds(self, milliseconds: int) -> str:
        seconds = max(0.0, milliseconds / 1000.0)
        return self.tr("{seconds:.1f} с").format(seconds=seconds)

    def _update_codex_vscode_test_countdown_visibility(self) -> None:
        if not hasattr(self, "codex_vscode_test_countdown_label"):
            return
        visible = self._codex_vscode_fixed_delay_test_countdown_enabled()
        self.codex_vscode_test_countdown_label.setVisible(visible)
        if not visible:
            if hasattr(self, "codex_vscode_test_countdown_timer"):
                self.codex_vscode_test_countdown_timer.stop()
            self._codex_vscode_test_countdown_deadline = None
            self._codex_vscode_test_pending_delay_ms = None
            return
        self._update_codex_vscode_test_countdown_label()

    def _update_codex_vscode_test_countdown_label(self) -> None:
        if not hasattr(self, "codex_vscode_test_countdown_label"):
            return
        deadline = self._codex_vscode_test_countdown_deadline
        if deadline is None:
            delay_ms = self._codex_vscode_test_pending_delay_ms
            if delay_ms is None:
                delay_ms = self._codex_vscode_fixed_delay_ms()
            self.codex_vscode_test_countdown_label.setText(
                self.tr("Пауза после Prepare: {seconds}").format(
                    seconds=self._format_codex_vscode_countdown_seconds(
                        delay_ms
                    )
                )
            )
            return
        remaining_ms = int(max(0.0, deadline - time.monotonic()) * 1000)
        if remaining_ms <= 0:
            self.codex_vscode_test_countdown_timer.stop()
            self._codex_vscode_test_countdown_deadline = None
            self.codex_vscode_test_countdown_label.setText(
                self.tr("Пауза подготовки завершена")
            )
            return
        self.codex_vscode_test_countdown_label.setText(
            self.tr("Подготовка через {seconds}").format(
                seconds=self._format_codex_vscode_countdown_seconds(remaining_ms)
            )
        )

    def _codex_vscode_test_countdown_ms_from_result(self, result) -> int:
        delay_ms = self._codex_vscode_fixed_delay_ms()
        request_path = getattr(result, "request_path", None)
        if request_path is None:
            return delay_ms
        try:
            with open(os.fspath(request_path), "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            bridge_options = payload.get("bridge_options")
            if not isinstance(bridge_options, dict):
                return delay_ms
            return max(0, int(bridge_options.get("readiness_fixed_delay_ms", delay_ms)))
        except Exception:
            logger.exception(
                "Failed to read the fixed-delay countdown from the Codex request"
            )
            return delay_ms

    def _start_codex_vscode_test_countdown(self, delay_ms: int | None = None) -> None:
        if not self._codex_vscode_fixed_delay_test_countdown_enabled():
            return
        if delay_ms is None:
            delay_ms = self._codex_vscode_fixed_delay_ms()
        delay_ms = max(0, int(delay_ms))
        self._codex_vscode_test_pending_delay_ms = None
        self._codex_vscode_test_countdown_deadline = (
            time.monotonic() + delay_ms / 1000.0
        )
        self.codex_vscode_test_countdown_timer.start()
        self._update_codex_vscode_test_countdown_label()

    def _code_mode_base_entries(self) -> list[tuple[str, str]]:
        return [
            (target.display_name, target.target_id)
            for target in agent_ide_targets()
            if target.generation_supported
        ]

    def _code_mode_badge(self, mode: str) -> str:
        normalized = str(mode or "").strip().lower()
        if normalized == "codegen":
            return self.tr("Встроенный")
        if normalized == "generic_manual":
            return self.tr("Ручной")
        return self.tr("Внешний")

    def _format_code_mode_label(self, label: str, mode: str) -> str:
        base_label = str(label or mode or "").strip()
        if not base_label:
            base_label = str(mode or "").strip()
        return f"{base_label} [{self._code_mode_badge(mode)}]"

    def _populate_code_mode_combo(self, selected_mode: str | None = None) -> None:
        current_mode = str(selected_mode or self.code_mode or "pearai")
        self.code_mode_combo.blockSignals(True)
        self.code_mode_combo.clear()

        for label, mode in self._code_mode_base_entries():
            self.code_mode_combo.addItem(self._format_code_mode_label(label, mode), mode)
            if mode == "codegen":
                self.code_mode_combo.setItemData(self.code_mode_combo.count() - 1, codegen_connection_help(), Qt.ItemDataRole.ToolTipRole)

        mode_index = self.code_mode_combo.findData(current_mode)
        if mode_index < 0:
            logger.error(
                "Configured code mode is unavailable and will not be changed: %s",
                current_mode,
            )
            self.code_mode_combo.addItem(
                self._format_code_mode_label(current_mode, current_mode),
                current_mode,
            )
            mode_index = self.code_mode_combo.findData(current_mode)
        if mode_index >= 0:
            self.code_mode_combo.setCurrentIndex(mode_index)
        self.code_mode_combo.blockSignals(False)
        self._log_available_code_modes_once()

    def _log_available_code_modes_once(self) -> None:
        if self._logged_code_mode_entries or not hasattr(self, "code_mode_combo"):
            return
        entries = [
            (
                str(self.code_mode_combo.itemText(index) or ""),
                str(self.code_mode_combo.itemData(index) or ""),
            )
            for index in range(self.code_mode_combo.count())
        ]
        logger.info(
            "IdeInteractionTab: available code modes=%s codegen_available=%s current=%s",
            entries,
            self._codegen_mode_available,
            self.code_mode_combo.currentData(),
        )
        self._logged_code_mode_entries = True

    def _update_editor_settings_visibility(self) -> None:
        current_mode = str(self.code_mode or "").strip().lower()
        selected_ide = str(self.selected_ide or "").strip().lower()
        visible_modes = {current_mode}
        if selected_ide in {"codex_vscode", "codex_cli"}:
            visible_modes.add(selected_ide)
        for mode, group in self._editor_groups.items():
            if group is not None:
                available = mode != "codegen" or self._codegen_mode_available
                group.setVisible(available and mode in visible_modes)
        self._update_codex_vscode_test_countdown_visibility()

    def _update_selection_handoff_hint(self) -> None:
        """Explain whether a selection is sent immediately or queued.

        The Codex bridge deliberately does not press Send on behalf of the
        user. Keeping this copy next to the selection toggle prevents the
        setting from promising a stronger delivery guarantee than the
        selected integration actually provides.
        """
        label = getattr(self, "send_to_ide_hint_label", None)
        if label is None:
            return
        selected_ide = getattr(self, "selected_ide", None)
        if hasattr(self, "ide_combo"):
            selected_ide = self.ide_combo.currentData() or selected_ide
        if selected_ide == "codex_cli":
            text = self.tr(
                "Каждая передача создаёт новое задание и открывает его в Codex Desktop "
                "или Codex в Screph согласно выбранному интерфейсу. Сохраните изменения "
                "в других редакторах перед передачей; результат проверяйте в выбранном Codex."
            )
        elif selected_ide == "codex_vscode":
            text = self.tr(
                "Снимок фиксируется после подтверждения голосового описания "
                "(либо через 60 секунд без подтверждения). Для Codex VS Code "
                "новая область ставится в очередь. "
                "В VS Code запустите «Screph: Prepare Next or Retry Task in "
                "Codex»: bridge приложит файлы и скопирует prompt. Вставьте "
                "его в composer, проверьте и нажмите Send вручную."
            )
        elif selected_ide == "trae":
            text = self.tr(
                "Снимок фиксируется после подтверждения голосового описания "
                "(либо через 60 секунд без подтверждения). Для Trae команда "
                "ввода отправляется в выбранное окно; проверьте нужный чат."
            )
        elif selected_ide == "pearai":
            text = self.tr(
                "Снимок фиксируется после подтверждения голосового описания "
                "(либо через 60 секунд без подтверждения) и записывается как "
                "typed task в очередь PearAI. Проверьте target chat."
            )
        elif selected_ide == "generic_manual":
            text = self.tr(
                "Screph создаёт проверенный manual request и ничего не "
                "отправляет автоматически. Приложите перечисленные файлы и "
                "вставьте prompt в выбранную agent IDE вручную."
            )
        else:
            text = self.tr("Поведение зависит от выбранной IDE.")
        label.setText(text)

    def retranslate_ui(self):
        self.codex_cli_model.refresh()
        self.codex_cli_account.retranslate_ui()
        for combo in (self.ide_combo, self.code_mode_combo):
            index = combo.findData("codegen")
            if index >= 0:
                combo.setItemData(index, codegen_connection_help(), Qt.ItemDataRole.ToolTipRole)
        self.codex_cli_open_button.setText(self.tr("Открыть Codex в папке…"))
        self.codex_cli_resume_button.setText(self.tr("Продолжить в Codex…"))
        self.codex_cli_group.setTitle(self.tr("Codex: Screph или Desktop"))
        self.ide_group.setTitle(self.tr("Новые области: целевая IDE"))
        self.ide_label.setText(self.tr("Куда передавать новые области:"))
        self.setup_ide_button.setText(
            self.tr("Открыть / настроить целевую IDE для новых областей")
        )
        self.send_group.setTitle(self.tr("Автопередача новых областей"))
        self.send_to_ide_checkbox.setText(
            self.tr("Передавать каждую новую область после голосового описания")
        )
        self._update_selection_handoff_hint()
        self.test_group.setTitle(self.tr("Проверка редактора кода"))
        self.test_send_button.setText(
            self.tr("Протестировать редактор кода")
        )
        self._update_codex_vscode_test_countdown_label()
        if hasattr(self, "pearai_group"):
            self.pearai_group.setTitle(self.tr("Интеграция PearAI"))
        # if hasattr(self, "pearai_enabled_checkbox"):
        #     self.pearai_enabled_checkbox.setText(self.tr("Enable PearAI integration"))
        if hasattr(self, "pearai_exec_label"):
            self.pearai_exec_label.setText(self.tr("Путь к PearAI:"))
        if hasattr(self, "pearai_exec_browse_btn"):
            self.pearai_exec_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "pearai_workspace_label"):
            self.pearai_workspace_label.setText(self.tr("Рабочая папка:"))
        if hasattr(self, "pearai_workspace_browse_btn"):
            self.pearai_workspace_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "pearai_args_label"):
            self.pearai_args_label.setText(self.tr("Доп. аргументы:"))
        if hasattr(self, "pearai_consent_button"):
            self.pearai_consent_button.setText(
                self.tr("Изменить согласие расширения")
            )
        if hasattr(self, "codex_vscode_group"):
            self.codex_vscode_group.setTitle(self.tr("Интеграция Codex VS Code"))
        if hasattr(self, "codex_vscode_exec_label"):
            self.codex_vscode_exec_label.setText(self.tr("Путь к VS Code:"))
        if hasattr(self, "codex_vscode_exec_browse_btn"):
            self.codex_vscode_exec_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codex_vscode_workspace_label"):
            self.codex_vscode_workspace_label.setText(self.tr("Рабочая папка:"))
        if hasattr(self, "codex_vscode_workspace_browse_btn"):
            self.codex_vscode_workspace_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codex_vscode_args_label"):
            self.codex_vscode_args_label.setText(self.tr("Доп. аргументы:"))
        if hasattr(self, "codex_vscode_fixed_delay_label"):
            self.codex_vscode_fixed_delay_label.setText(
                self.tr("Задержка перед подготовкой:")
            )
        if hasattr(self, "codex_vscode_consent_button"):
            self.codex_vscode_consent_button.setText(
                self.tr("Изменить согласие расширения")
            )
        if hasattr(self, "code_mode_label"):
            self.code_mode_label.setText(self.tr("Редактор кода:"))
        if hasattr(self, "code_mode_combo"):
            self._populate_code_mode_combo(self.code_mode)
        if hasattr(self, "agent_handoff_group"):
            self.agent_handoff_group.setTitle(
                self.tr("Передача проекта агентам")
            )
        if hasattr(self, "agent_handoff_info"):
            self.agent_handoff_info.set_content(
                self.tr("Как проект передаётся агенту"),
                self.tr(
                    "При передаче в IDE Screph использует исходные файлы проекта или отдельную копию "
                    "и передаёт необходимые стартовые ресурсы. Компоновка определяет объём "
                    "данных, доступных агенту сразу, с учётом возможностей выбранной IDE. "
                    "Можно копировать все данные или отдельные категории; остальные файлы остаются общими с проектом. "
                    "Настройки хранения ниже относятся к подготовленным передачам и снимкам; "
                    "активные задачи не удаляются по сроку хранения."
                )
            )
        if hasattr(self, "projection_strategy_label"):
            self.projection_strategy_label.setText(
                self.tr("Экспериментальная компоновка данных по умолчанию:")
            )
        self.project_file_policy_label.setText(self.tr("Файлы проекта при передаче:"))
        self.project_file_policy_editor.retranslate_ui()
        self.ask_project_file_policy_checkbox.setText(self.tr("Спрашивать перед каждой передачей"))
        if hasattr(self, "retention_settled_days_label"):
            self.retention_settled_days_label.setText(
                self.tr("Хранить завершённые передачи, дней:")
            )
        if hasattr(self, "retention_delivery_count_label"):
            self.retention_delivery_count_label.setText(
                self.tr("Максимум завершённых передач на рабочую папку:")
            )
        if hasattr(self, "retention_workspace_mib_label"):
            self.retention_workspace_mib_label.setText(
                self.tr("Лимит данных передачи на рабочую папку, МиБ:")
            )
        if hasattr(self, "retention_generation_days_label"):
            self.retention_generation_days_label.setText(
                self.tr("Хранить неиспользуемые поколения, дней:")
            )
        if hasattr(self, "retention_generation_count_label"):
            self.retention_generation_count_label.setText(
                self.tr("Максимум поколений снимка на проект:")
            )
        if hasattr(self, "retention_background_checkbox"):
            self.retention_background_checkbox.setText(
                self.tr("Очищать устаревшие данные передачи в фоне")
            )
        if hasattr(self, "retention_cleanup_button"):
            self.retention_cleanup_button.setText(
                self.tr("Предпросмотр и очистка данных передачи…")
            )
        if hasattr(self, "codegen_group"):
            self.codegen_group.setTitle(self.tr("Интеграция Screph Code"))
        if hasattr(self, "codegen_enabled_checkbox"):
            self.codegen_enabled_checkbox.setText(
                self.tr("Включить интеграцию Screph Code")
            )
        if hasattr(self, "codegen_project_label"):
            self.codegen_project_label.setText(self.tr("Папка проектов:"))
        if hasattr(self, "codegen_project_browse_btn"):
            self.codegen_project_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codegen_output_label"):
            self.codegen_output_label.setText(self.tr("Выходная папка:"))
        if hasattr(self, "codegen_output_browse_btn"):
            self.codegen_output_browse_btn.setText(self.tr("Обзор..."))
        self._update_editor_settings_visibility()

    def connect_signals(self):
        """Connecting signals"""
        if self._signals_connected:
            return
        # Connect the IDE selection
        self.ide_combo.currentIndexChanged.connect(self.on_ide_changed)
        self.project_file_policy_editor.changed.connect(self._on_project_file_policy_changed)
        self.ask_project_file_policy_checkbox.toggled.connect(self._on_ask_project_file_policy_changed)
        if hasattr(self, "code_mode_combo"):
            self.code_mode_combo.currentIndexChanged.connect(self.on_code_mode_changed)
        if hasattr(self, "projection_strategy_combo"):
            self.projection_strategy_combo.currentIndexChanged.connect(
                self._on_user_settings_changed
            )
        for control_name in (
            "retention_settled_days_control",
            "retention_delivery_count_control",
            "retention_workspace_mib_control",
            "retention_generation_days_control",
            "retention_generation_count_control",
        ):
            control = getattr(self, control_name, None)
            if control is not None:
                control.valueChanged.connect(
                    self._on_user_settings_changed
                )
        if hasattr(self, "retention_background_checkbox"):
            self.retention_background_checkbox.toggled.connect(
                self._on_user_settings_changed
            )
        if hasattr(self, "retention_cleanup_button"):
            self.retention_cleanup_button.clicked.connect(
                self.on_retention_cleanup_clicked
            )

        # Connect the send-to-IDE checkbox
        self.send_to_ide_checkbox.toggled.connect(self.on_send_to_ide_toggled)

        # Connect the "Code and IDE" section button
        self.setup_ide_button.clicked.connect(self.on_setup_ide_clicked)

        # Connect the test button
        self.test_send_button.clicked.connect(self.on_test_send_clicked)
        if hasattr(self, "pearai_exec_browse_btn"):
            self.pearai_exec_browse_btn.clicked.connect(
                self.on_pearai_exec_browse_clicked
            )
        if hasattr(self, "pearai_workspace_browse_btn"):
            self.pearai_workspace_browse_btn.clicked.connect(
                self.on_pearai_workspace_browse_clicked
            )
        # if hasattr(self, "pearai_enabled_checkbox"):
        #     self.pearai_enabled_checkbox.toggled.connect(
        #         self._sync_pearai_settings_to_manager
        #     )
        if hasattr(self, "pearai_exec_edit"):
            self.pearai_exec_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_workspace_edit"):
            self.pearai_workspace_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_args_edit"):
            self.pearai_args_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_consent_button"):
            self.pearai_consent_button.clicked.connect(
                self.on_pearai_consent_clicked
            )
        if hasattr(self, "codex_vscode_exec_browse_btn"):
            self.codex_vscode_exec_browse_btn.clicked.connect(
                self.on_codex_vscode_exec_browse_clicked
            )
        if hasattr(self, "codex_vscode_workspace_browse_btn"):
            self.codex_vscode_workspace_browse_btn.clicked.connect(
                self.on_codex_vscode_workspace_browse_clicked
            )
        if hasattr(self, "codex_vscode_exec_edit"):
            self.codex_vscode_exec_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_workspace_edit"):
            self.codex_vscode_workspace_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_args_edit"):
            self.codex_vscode_args_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_fixed_delay_control"):
            self.codex_vscode_fixed_delay_control.valueChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_consent_button"):
            self.codex_vscode_consent_button.clicked.connect(
                self.on_codex_vscode_consent_clicked
            )
        # if hasattr(self, "codegen_enabled_checkbox"):
        #     self.codegen_enabled_checkbox.toggled.connect(
        #         self._sync_codegen_settings_to_manager
        #     )
        if hasattr(self, "codegen_project_edit"):
            self.codegen_project_edit.textChanged.connect(
                self._sync_codegen_settings_to_manager
            )
        if hasattr(self, "codegen_output_edit"):
            self.codegen_output_edit.textChanged.connect(
                self._sync_codegen_settings_to_manager
            )
        self._signals_connected = True
        if hasattr(self, "codegen_project_browse_btn"):
            self.codegen_project_browse_btn.clicked.connect(
                self.on_codegen_project_browse_clicked
            )
        if hasattr(self, "codegen_output_browse_btn"):
            self.codegen_output_browse_btn.clicked.connect(
                self.on_codegen_output_browse_clicked
            )

    @staticmethod
    def _format_retention_bytes(size_bytes: int) -> str:
        size = max(0, int(size_bytes))
        if size >= 1024 * 1024 * 1024:
            return f"{size / (1024 * 1024 * 1024):.2f} GiB"
        if size >= 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MiB"
        if size >= 1024:
            return f"{size / 1024:.1f} KiB"
        return f"{size} B"

    def on_retention_cleanup_clicked(self) -> None:
        """Preview reference-aware cleanup and require explicit confirmation."""

        try:
            from ide_interaction.agent_handoff_v2.retention import (
                AgentHandoffRetentionManager,
                retention_policy_from_settings,
            )

            self._persist_view_model_from_widgets()
            manager = AgentHandoffRetentionManager(
                policy=retention_policy_from_settings(self.settings_manager),
            )
            preview = manager.run(dry_run=True)
            candidate_bytes = sum(
                item.size_bytes
                for item in preview.items
                if item.action == "remove"
            )
            protected = sum(preview.protected_counts.values())
            if preview.candidate_count == 0:
                details = self.tr(
                    "Подходящих для удаления данных нет.\n"
                    "Защищённых активных/current объектов: {protected}."
                ).format(protected=protected)
                if preview.errors:
                    details += self.tr(
                        "\n\nНекоторые объекты оставлены из-за ошибок проверки:\n"
                    ) + "\n".join(preview.errors[:5])
                notifications.information(
                    self,
                    self.tr("Очистка Agent Handoff"),
                    details,
                )
                return
            summary = self.tr(
                "Будут удалены только завершённые и неиспользуемые объекты.\n\n"
                "Кандидатов: {count}\n"
                "Объём: {size}\n"
                "Защищённых active/current объектов: {protected}\n\n"
                "Перед удалением delivery-history будет сохранён ограниченный "
                "диагностический receipt. Продолжить?"
            ).format(
                count=preview.candidate_count,
                size=self._format_retention_bytes(candidate_bytes),
                protected=protected,
            )
            if preview.errors:
                summary += self.tr(
                    "\n\nОбъекты с ошибками проверки не будут удалены: {count}."
                ).format(count=len(preview.errors))
            answer = QMessageBox.question(
                self,
                self.tr("Подтверждение очистки Agent Handoff"),
                summary,
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            result = manager.run(dry_run=False)
            message = self.tr(
                "Очистка завершена.\n\n"
                "Удалено файлов/каталогов: {files}\n"
                "Освобождено: {size}\n"
                "Удалено записей delivery-history: {rows}"
            ).format(
                files=result.removed_files,
                size=self._format_retention_bytes(result.removed_bytes),
                rows=result.removed_delivery_rows,
            )
            if result.errors:
                message += self.tr(
                    "\n\nЧасть объектов сохранена из-за ошибок проверки:\n"
                ) + "\n".join(result.errors[:5])
                notifications.warning(
                    self,
                    self.tr("Очистка Agent Handoff"),
                    message,
                )
            else:
                notifications.information(
                    self,
                    self.tr("Очистка Agent Handoff"),
                    message,
                )
        except Exception as exc:
            logger.exception("Failed to clear Agent Handoff data")
            notifications.critical(
                self,
                self.tr("Ошибка очистки Agent Handoff"),
                self.tr(
                    "Очистка не выполнена. Активные данные не удалены.\n\n{error}"
                ).format(error=str(exc)),
            )

    @user_settings_action
    def on_ide_changed(self, index):
        """IDE change handler

        Args:
            index: Index of the selected item
        """
        if not self._accept_codegen_choice(self.ide_combo, self.selected_ide):
            return
        self.selected_ide = self.ide_combo.itemData(index)
        logger.info(f"IDE selected: {self.selected_ide}")
        self._update_selection_handoff_hint()
        self._update_editor_settings_visibility()
        self._sync_ide_settings_to_manager()

    @user_settings_action
    def on_send_to_ide_toggled(self, checked):
        """Handler for toggling the send-to-IDE checkbox

        Args:
            checked: Checkbox state
        """
        self.send_to_ide_enabled = checked
        logger.info(f"Sending to the IDE is {'enabled' if checked else 'disabled'}")
        self._sync_ide_settings_to_manager()

    @user_settings_action
    def on_code_mode_changed(self, index):
        if not self._accept_codegen_choice(self.code_mode_combo, self.code_mode):
            return
        combo_text = self.code_mode_combo.currentText()
        combo_data = self.code_mode_combo.itemData(index)
        previous_mode = self.code_mode
        self.code_mode = combo_data
        logger.info(
            "IdeInteractionTab: Selected code mode changed from '%s' to '%s' (index=%s, text='%s', data='%s')",
            previous_mode,
            self.code_mode,
            index,
            combo_text,
            combo_data,
        )
        self._sync_code_mode_to_manager()
        self._update_editor_settings_visibility()
        logger.info(f"Code working mode selected: {self.code_mode}")

    def _accept_codegen_choice(self, combo, previous_mode):
        if combo.currentData() != "codegen":
            return True
        status = get_codegen_status(settings_manager=self.settings_manager, discover_models=False)
        if status.get("available"):
            return True
        with QSignalBlocker(combo):
            combo.setCurrentIndex(combo.findData(previous_mode))
        self._codegen_choice_combo = combo
        if self._codegen_connection_dialog is None:
            dialog = CodegenConnectionDialog(self)
            dialog.llm_settings_requested.connect(self.llm_settings_requested.emit)
            dialog.codex_requested.connect(self._select_codex_instead)
            self._codegen_connection_dialog = dialog
        self._codegen_connection_dialog.show()
        self._codegen_connection_dialog.raise_()
        self._codegen_connection_dialog.activateWindow()
        return False

    def _select_codex_instead(self):
        combo = self._codegen_choice_combo
        if combo is not None:
            index = combo.findData("codex_cli")
            if index >= 0:
                combo.setCurrentIndex(index)

    def on_setup_ide_clicked(self):
        """Handler for pressing the "Code and IDE" section button"""
        try:
            if self.selected_ide == "codex_cli":
                self._open_codex_cli()
            elif self.selected_ide == "trae":
                # Start window selection
                from ide_interaction.trae.window_selector import run_window_selector

                run_window_selector()
                logger.info("Window selection for Trae started")
            elif self.selected_ide == "codex_vscode":
                from ide_interaction.codex_vscode.codex_vscode_launcher import (
                    CodexVSCodeInteraction,
                )

                interaction = CodexVSCodeInteraction(self.settings_manager)
                if interaction.open():
                    logger.info("Codex VS Code started to receive selection prompts")
                else:
                    logger.warning("Could not open Codex VS Code for the Screph workspace")
                    notifications.critical(
                        self,
                        self.tr("Ошибка Codex VS Code"),
                        self.tr(
                            "Не удалось открыть Codex VS Code для workspace Screph"
                        ),
                    )
            elif self.selected_ide == "pearai":
                from ide_interaction.pearai.pearai_launcher import (
                    PearAIInteraction,
                )

                interaction = PearAIInteraction(self.settings_manager)
                if not interaction.open():
                    notifications.critical(
                        self,
                        self.tr("Ошибка PearAI"),
                        self.tr(
                            "Не удалось открыть PearAI для настроенного workspace."
                        ),
                    )
            elif self.selected_ide == "generic_manual":
                notifications.information(
                    self,
                    self.tr("Generic manual bundle"),
                    self.tr(
                        "Для этой цели отдельная настройка не нужна. После "
                        "создания ROI Screph сохранит manual request рядом с "
                        "handoff bundle текущего проекта."
                    ),
                )
            else:
                logger.warning(f"Setup of IDE '{self.selected_ide}' is not implemented")
        except Exception as e:
            logger.error(f"Error while setting up the IDE: {str(e)}", exc_info=True)

    def _open_codex_cli(self, *, resume=False):
        if self._codex_cli_jobs.is_running:
            return
        directory = QFileDialog.getExistingDirectory(self, self.tr("Папка кода для Codex"))
        if not directory:
            return
        from ide_interaction.codex_cli import CodexCLIInteraction
        from pathlib import Path
        interaction = CodexCLIInteraction(self.settings_manager)
        self.codex_cli_open_button.setEnabled(False)
        self.codex_cli_resume_button.setEnabled(False)

        def execute(_request, token):
            token.checkpoint()
            interaction.resume(Path(directory)) if resume else interaction.open(Path(directory))
            return {"workspace": directory, "presentation": interaction.last_presentation}

        self._codex_cli_jobs.start("codex_open", execute, timeout_seconds=30)

    def _codex_cli_launch_finished(self, result):
        self.codex_cli_open_button.setEnabled(True)
        self.codex_cli_resume_button.setEnabled(True)
        self.test_send_button.setEnabled(True)
        if not result.ok:
            notifications.warning(self, self.tr("Codex для кода"),
                                result.error.message if result.error else self.tr("Не удалось открыть Codex."))
        elif result.request.operation == "codex_open" and result.value["presentation"] == "custom":
            from ide_interaction.codex_session_ui import show_coding_session
            show_coding_session(self, result.value["workspace"])
        elif result.request.operation == "codex_test":
            notifications.information(self, self.tr("Тест инструмента кода"),
                self.tr("Codex открыт с тестовым заданием. Проверьте ответ в окне Codex."))

    def _run_code_tool_test_send(self, *, show_success_dialog: bool = True):
        try:
            from ide_interaction.test_send_project import (
                send_ide_test_document_and_text,
            )

            mode = self._current_code_mode()
            result = send_ide_test_document_and_text(
                mode,
                self.settings_manager,
            )
            logger.info(
                "Test send of the code tool prepared: "
                "mode=%s project=%s document=%s request=%s method=%s",
                result.mode,
                result.project_dir,
                result.document_path,
                result.request_path,
                result.method,
            )
            if show_success_dialog:
                if mode == "codex_vscode":
                    message = self.tr(
                        "Тестовая задача для {tool_name} поставлена в очередь.\n\n"
                        "Папка проекта:\n{project}\n\n"
                        "Документ:\n{document}\n\n"
                        "В VS Code запустите «Screph: Prepare Next or Retry "
                        "Task in Codex», вставьте скопированный prompt в Codex, "
                        "проверьте его и нажмите Send."
                    )
                else:
                    message = self.tr(
                        "Тестовая отправка в {tool_name} подготовлена.\n\n"
                        "Папка проекта:\n{project}\n\n"
                        "Документ:\n{document}\n\n"
                        "Для выбранного инструмента подготовлены текст prompt и "
                        "документ с фразой «тест»."
                    )
                notifications.information(
                    self,
                    self.tr("Тест инструмента кода"),
                    message.format(
                        tool_name=result.display_name,
                        project=result.project_dir,
                        document=result.document_path,
                    ),
                )
            return result
        except Exception as e:
            logger.error(
                "Error test-sending the document and text to the code tool: %s",
                str(e),
                exc_info=True,
            )
            notifications.critical(
                self,
                self.tr("Ошибка инструмента кода"),
                self.tr(
                    "Не удалось выполнить тестовую отправку документа и текста "
                    "в выбранный инструмент кода:\n{}"
                ).format(e),
            )
            return False

    def on_test_send_clicked(self):
        """Handler for pressing the send test button"""
        if self._current_code_mode() == "codex_cli":
            if self._codex_cli_jobs.is_running:
                return
            from ide_interaction.test_send_project import send_ide_test_document_and_text
            settings = self.settings_manager
            self.test_send_button.setEnabled(False)
            self.codex_cli_open_button.setEnabled(False)
            self.codex_cli_resume_button.setEnabled(False)
            def execute(_request, token):
                token.checkpoint()
                return send_ide_test_document_and_text("codex_cli", settings)
            self._codex_cli_jobs.start("codex_test", execute, timeout_seconds=120)
            return
        try:
            use_countdown = self._codex_vscode_fixed_delay_test_countdown_enabled()
            result = self._run_code_tool_test_send(show_success_dialog=True)
            if result and use_countdown:
                self.codex_vscode_test_countdown_timer.stop()
                self._codex_vscode_test_countdown_deadline = None
                self._codex_vscode_test_pending_delay_ms = (
                    self._codex_vscode_test_countdown_ms_from_result(result)
                )
                self._update_codex_vscode_test_countdown_label()
        except Exception as e:
            logger.error(f"Error while testing the sending: {str(e)}", exc_info=True)

    def on_pearai_exec_browse_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Выберите PearAI.exe"),
                "",
                self.tr("Исполняемые файлы (*.exe);;Все файлы (*)"),
            )
            if file_path:
                self.pearai_exec_edit.setText(file_path)
        except Exception as e:
            logger.error(f"Error selecting PearAI.exe: {str(e)}", exc_info=True)

    def on_pearai_workspace_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку workspace")
            )
            if directory:
                self.pearai_workspace_edit.setText(directory)
        except Exception as e:
            logger.error(f"Error selecting the workspace: {str(e)}", exc_info=True)

    @user_settings_action
    def on_pearai_consent_clicked(self):
        try:
            from ide_interaction.pearai.pearai_extension_dialog import (
                ask_pearai_bridge_consent,
            )
        except Exception as e:
            logger.error(f"Failed to open the consent dialog: {str(e)}")
            return
        choice = ask_pearai_bridge_consent()
        if choice is None:
            return
        persist_bridge_extension_consent(
            self.settings_manager,
            "pearai",
            bool(choice),
        )

    def on_codex_vscode_exec_browse_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Выберите Code.exe или code.cmd"),
                "",
                self.tr("Исполняемые файлы (*.exe *.cmd);;Все файлы (*)"),
            )
            if file_path:
                self.codex_vscode_exec_edit.setText(file_path)
        except Exception as e:
            logger.error(
                f"Error selecting the VS Code executable: {str(e)}",
                exc_info=True,
            )

    def on_codex_vscode_workspace_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку workspace")
            )
            if directory:
                self.codex_vscode_workspace_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Error selecting the Codex VS Code workspace: {str(e)}",
                exc_info=True,
            )

    @user_settings_action
    def on_codex_vscode_consent_clicked(self):
        try:
            from ide_interaction.codex_vscode.codex_extension_dialog import (
                ask_codex_vscode_bridge_consent,
            )
        except Exception as e:
            logger.error(f"Failed to open the Codex VS Code consent dialog: {str(e)}")
            return
        choice = ask_codex_vscode_bridge_consent()
        if choice is None:
            return
        persist_bridge_extension_consent(
            self.settings_manager,
            "codex_vscode",
            bool(choice),
        )

    def on_codegen_project_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку проектов")
            )
            if directory:
                self.codegen_project_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Error selecting the projects folder: {str(e)}", exc_info=True
            )

    def on_codegen_output_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите выходную папку")
            )
            if directory:
                self.codegen_output_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Error selecting the output folder: {str(e)}", exc_info=True
            )

    def _open_path_in_explorer(self, path) -> None:
        try:
            target = os.fspath(path)
            if os.path.exists(target):
                subprocess.run(["explorer", "/select,", target], check=False)
        except Exception as e:
            logger.error(f"Error opening the file explorer: {str(e)}", exc_info=True)

    @user_settings_action
    def _on_user_settings_changed(self, *_args):
        self._persist_view_model_from_widgets()

    @user_settings_action
    def _on_project_file_policy_changed(self, *_args):
        IDE_SETTINGS.save(
            self.settings_manager,
            key="agent_handoff.project_file_policy",
            value=self.project_file_policy_editor.policy(),
            context="IdeInteractionTab",
        )

    @user_settings_action
    def _on_ask_project_file_policy_changed(self, checked):
        IDE_SETTINGS.save(
            self.settings_manager,
            key="agent_handoff.ask_project_file_policy",
            value=checked,
            context="IdeInteractionTab",
        )
        self._refresh_project_file_preferences()

    def _refresh_project_file_preferences(self):
        preferences = self._view_model.with_current_project_preferences(self.settings_manager)
        blockers = (QSignalBlocker(self.project_file_policy_editor), QSignalBlocker(self.ask_project_file_policy_checkbox))
        self.project_file_policy_editor.set_policy(preferences.project_file_policy)
        self.ask_project_file_policy_checkbox.setChecked(preferences.ask_project_file_policy)
        del blockers

    def showEvent(self, event):
        self._refresh_project_file_preferences()
        super().showEvent(event)

    @user_settings_action
    def _sync_pearai_settings_to_manager(self):
        try:
            self._persist_view_model_from_widgets()
            logger.info(
                "Synchronizing PearAI settings: exec_path='%s', workspace='%s', extra_args='%s'",
                self._view_model.pearai_executable_path,
                self._view_model.pearai_workspace,
                self._view_model.pearai_extra_args,
            )
        except Exception as e:
            logger.error(f"Error synchronizing PearAI settings: {str(e)}", exc_info=True)

    @user_settings_action
    def _sync_codex_vscode_settings_to_manager(self):
        try:
            self._persist_view_model_from_widgets()
            logger.info(
                "Synchronizing Codex VS Code settings: exec_path='%s', workspace='%s', extra_args='%s'",
                self._view_model.codex_vscode_executable_path,
                self._view_model.codex_vscode_workspace,
                self._view_model.codex_vscode_extra_args,
            )
            self._update_codex_vscode_test_countdown_visibility()
        except Exception as e:
            logger.error(
                f"Error synchronizing Codex VS Code settings: {str(e)}",
                exc_info=True,
            )

    @user_settings_action
    def _sync_codegen_settings_to_manager(self):
        try:
            self._persist_view_model_from_widgets()
            logger.info(
                "Synchronizing Codegen settings: project_dir='%s', output_dir='%s'",
                self._view_model.codegen_project_dir,
                self._view_model.codegen_output_dir,
            )
        except Exception as e:
            logger.error(
                f"Error synchronizing Codegen settings: {str(e)}", exc_info=True
            )

    def _sync_ide_settings_to_manager(self):
        try:
            self._persist_view_model_from_widgets()
        except Exception as e:
            logger.error(f"Error synchronizing IDE settings: {str(e)}", exc_info=True)

    def _sync_code_mode_to_manager(self):
        try:
            saved = self._persist_view_model_from_widgets()
            logger.info(
                "IdeInteractionTab: Syncing code mode '%s' to settings (combo_index=%s)",
                self._view_model.code_mode,
                self.code_mode_combo.currentIndex()
                if hasattr(self, "code_mode_combo")
                else None,
            )
            logger.info(
                "IdeInteractionTab: code.mode saved=%s current='%s'",
                saved,
                self._view_model.code_mode,
            )
        except Exception as e:
            logger.error(f"Error synchronizing the code mode: {str(e)}", exc_info=True)

    def load_config(self, config_data):
        """Loading settings from the configuration

        Args:
            config_data: Dictionary with settings
        """
        try:
            _ = config_data
            self._view_model = IdeInteractionSettingsViewModel.load(self.settings_manager)
            self._sync_public_state_from_view_model()
            self._apply_view_model_to_widgets()
            logger.debug("The \"Code and IDE\" section loaded from the configuration")
        except Exception as e:
            logger.error(f"Error while loading IDE settings: {str(e)}", exc_info=True)

    def get_config(self):
        """Getting the current settings

        Returns:
            dict: Dictionary with settings
        """
        self._persist_view_model_from_widgets(refresh_preferences=True)
        return self._view_model.to_legacy_config_dict()
