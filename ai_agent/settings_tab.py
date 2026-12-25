"""Qt settings page "Agents": the agent of Screph, the connected agents and what is common to them."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QEvent, QLocale, QMetaMethod, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from runtime.qt_jobs import QtJobController
from ui_common.scroll_area import install_scroll_area_content_guard
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from settings_modules.tabs.base_settings_tab import BaseSettingsTab
from llm.ui.codex_permissions import CodexPermissionWidget
from gui.agent_skills_settings_tab import AgentSkillsSettingsTab
from .action_permissions_widget import ActionPermissionsWidget
from .history import ACTION_JOURNAL_DAYS
from .settings_agents import ConnectedAgentsGroup, ScrephAgentGroup, configure_combo, secondary_label
from .settings_view_model import (
    AIAgentSettingsViewModel,
    DEFAULT_LLM_COMPETENCE_ROLES,
    ROLE_KEYS,
)


@dataclass(frozen=True)
class _NumericParam:
    name: str
    label: str
    kind: str
    default: int
    min_value: int
    max_value: int
    step: int
    suffix: str = ""
    help: str = ""
    special_value_text: str = ""


def _saved_dialogue_space():
    """The last estimate, whoever made it: one small file, no walk and no question to the disk."""
    from screph_storage import space

    from .chat.session_storage import dialogue_storage
    from .chat.workspace_store import default_sessions_root

    return space.saved(dialogue_storage(default_sessions_root()))


class AIAgentSettingsTab(BaseSettingsTab):
    """What a person decides first stands above: the two kinds of agents, then what is common to them."""

    # Commands which the window with this page answers; without an answer their buttons are not shown.
    external_connection_requested = Signal()
    llm_settings_requested = Signal()
    voice_settings_requested = Signal()

    def __init__(self, settings_manager, parent=None):
        super().__init__(settings_manager, parent)
        self.setObjectName("agentSettingsTab")
        self._loading = True
        self.competence_checkboxes: dict[str, QCheckBox] = {}
        self._init_ui()
        self._load_settings()
        self._loading = False

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("agentSettingsTabs")
        self.tabs.setAccessibleName(self.tr("Настройки агентов"))
        main_layout.addWidget(self.tabs)

        scroll = QScrollArea(self.tabs)
        self.settings_page = scroll
        scroll.setObjectName("agentGeneralSettingsPage")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.tabs.addTab(scroll, self.tr("Настройки"))

        content = QWidget()
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.screph_agent = ScrephAgentGroup(self.settings_manager, content)
        self.enabled_checkbox = self.screph_agent.enabled_checkbox
        self.default_backend_combo = self.screph_agent.backend_combo
        self.codex_reasoning_effort_combo = self.screph_agent.effort_combo
        self.screph_agent.models_requested.connect(self.llm_settings_requested)
        layout.addWidget(self.screph_agent)

        self.connected_agents = ConnectedAgentsGroup(self.settings_manager, content)
        self.external_connection_button = self.connected_agents.connection_button
        self.mcp_practice_button = self.connected_agents.practice_button
        self.connected_agents.connection_requested.connect(self.external_connection_requested)
        self.connected_agents.practice_requested.connect(self._open_mcp_practice)
        layout.addWidget(self.connected_agents)

        self.common_group = QGroupBox(self.tr("Общее для агентов"))
        common_layout = QFormLayout(self.common_group)
        common_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.common_group)

        self.general_group = QGroupBox(self.tr("Запуск"))
        general_layout = QFormLayout(self.general_group)
        general_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.activation_mode_combo = QComboBox()
        configure_combo(self.activation_mode_combo)
        self.activation_mode_combo.addItem(self.tr("Проактивно"), "proactive")
        self.activation_mode_combo.addItem(self.tr("Только кнопка"), "button_only")
        self.activation_mode_label = QLabel(self.tr("Режим запуска:"))
        self.action_display_mode_combo = QComboBox(self)
        self.action_display_mode_combo.setObjectName("agentActionDisplayMode")
        self.action_display_mode_combo.setAccessibleName(self.tr("Показ действий агента"))
        configure_combo(self.action_display_mode_combo)
        from .action_display_modes import action_display_mode_label, action_display_modes_tooltip
        from .settings_schema import ACTION_DISPLAY_MODES
        for mode in ACTION_DISPLAY_MODES:
            self.action_display_mode_combo.addItem(action_display_mode_label(mode), mode)
        self.action_display_mode_combo.setToolTip(action_display_modes_tooltip())
        self.action_display_mode_label = QLabel(self.tr("Показ действий агента:"))
        self.action_display_mode_label.setBuddy(self.action_display_mode_combo)
        self.proactive_priority_control = NumericParamControl(
            _NumericParam(
                name="agent_proactive_min_priority",
                label=self.tr("Минимальный приоритет подсказки"),
                kind="int",
                default=50,
                min_value=0,
                max_value=100,
                step=1,
            ),
            50,
            self,
        )
        self.proactive_priority_label = QLabel(
            self.tr("Минимальный приоритет подсказки:")
        )
        self.proactive_cooldown_control = NumericParamControl(
            _NumericParam(
                name="agent_proactive_cooldown_seconds",
                label=self.tr("Пауза между автоподсказками"),
                kind="int",
                default=30,
                min_value=1,
                max_value=3600,
                step=1,
                suffix=self.tr(" сек."),
            ),
            30,
            self,
        )
        self.proactive_cooldown_label = QLabel(
            self.tr("Пауза между автоподсказками:")
        )
        self.proactive_snooze_control = NumericParamControl(
            _NumericParam(
                name="agent_proactive_snooze_minutes",
                label=self.tr("Отложить автоподсказки на"),
                kind="int",
                default=10,
                min_value=1,
                max_value=1440,
                step=1,
                suffix=self.tr(" мин."),
            ),
            10,
            self,
        )
        self.proactive_snooze_label = QLabel(
            self.tr("Отложить автоподсказки на:")
        )
        self.repeat_escalation_control = NumericParamControl(
            _NumericParam(
                name="agent_proactive_repeat_escalation_count",
                label=self.tr("Повышать повторяющуюся подсказку после"),
                kind="int",
                default=3,
                min_value=1,
                max_value=100,
                step=1,
            ),
            3,
            self,
        )
        self.repeat_escalation_label = QLabel(
            self.tr("Повышать повторяющуюся подсказку после:")
        )
        self.repeat_boost_control = NumericParamControl(
            _NumericParam(
                name="agent_proactive_repeat_priority_boost",
                label=self.tr("Прирост приоритета повтора"),
                kind="int",
                default=15,
                min_value=0,
                max_value=100,
                step=1,
            ),
            15,
            self,
        )
        self.repeat_boost_label = QLabel(
            self.tr("Прирост приоритета повтора:")
        )
        general_layout.addRow(self.activation_mode_label, self.activation_mode_combo)
        common_layout.addRow(self.action_display_mode_label, self.action_display_mode_combo)
        self.permissions = CodexPermissionWidget(self.settings_manager, self)
        common_layout.addRow(self.permissions)
        layout.addWidget(self.general_group)

        # Proactive hint tuning applies only to one launch mode; keep it apart
        # from the launch choices instead of between them.
        self.proactive_group = QGroupBox(self.tr("Автоподсказки"))
        self.proactive_group.setObjectName("agentProactiveHintsGroup")
        proactive_layout = QFormLayout(self.proactive_group)
        proactive_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.proactive_hint_label = QLabel(
            self.tr("Действуют в режиме запуска «Проактивно».")
        )
        self.proactive_hint_label.setWordWrap(True)
        proactive_layout.addRow(self.proactive_hint_label)
        proactive_layout.addRow(
            self.proactive_priority_label,
            self.proactive_priority_control,
        )
        proactive_layout.addRow(
            self.proactive_cooldown_label,
            self.proactive_cooldown_control,
        )
        proactive_layout.addRow(
            self.proactive_snooze_label,
            self.proactive_snooze_control,
        )
        proactive_layout.addRow(
            self.repeat_escalation_label,
            self.repeat_escalation_control,
        )
        proactive_layout.addRow(
            self.repeat_boost_label,
            self.repeat_boost_control,
        )
        layout.addWidget(self.proactive_group)

        self.workspace_group = QGroupBox(self.tr("Окно агента"))
        workspace_layout = QFormLayout(self.workspace_group)
        workspace_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.long_tasks_workspace_checkbox = QCheckBox(
            self.tr("Открывать длинные запросы в рабочем окне")
        )
        self.workspace_default_view_combo = QComboBox()
        configure_combo(self.workspace_default_view_combo)
        self.workspace_default_view_combo.addItem(
            self.tr("Диалог и действия"),
            "chat_actions",
        )
        self.workspace_default_view_combo.addItem(self.tr("Хронология"), "timeline")
        self.workspace_default_view_combo.addItem(
            self.tr("Артефакты"),
            "artifacts",
        )
        self.workspace_default_view_label = QLabel(
            self.tr("Вид рабочего окна по умолчанию:")
        )
        self.action_timeline_checkbox = QCheckBox(
            self.tr("Показывать хронологию действий")
        )
        self.context_chips_checkbox = QCheckBox(
            self.tr("Показывать метки выбранного контекста")
        )
        self.cost_usage_checkbox = QCheckBox(
            self.tr("Показывать стоимость и потребление")
        )
        workspace_layout.addRow(self.long_tasks_workspace_checkbox)
        workspace_layout.addRow(
            self.workspace_default_view_label,
            self.workspace_default_view_combo,
        )
        workspace_layout.addRow(self.action_timeline_checkbox)
        workspace_layout.addRow(self.context_chips_checkbox)
        workspace_layout.addRow(self.cost_usage_checkbox)
        layout.addWidget(self.workspace_group)

        self.context_group = QGroupBox(self.tr("Контекст"))
        context_layout = QFormLayout(self.context_group)
        context_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.payload_mode_combo = QComboBox()
        configure_combo(self.payload_mode_combo)
        self.payload_mode_combo.addItem(self.tr("Только текст"), "text_only")
        self.payload_mode_combo.addItem(
            self.tr("Текст и изображения"),
            "text_with_images",
        )
        self.payload_mode_combo.addItem(
            self.tr("Текст и артефакты"),
            "text_with_artifacts",
        )
        self.payload_mode_combo.addItem(
            self.tr("Полный выбранный контекст"),
            "selected_full_context",
        )
        self.payload_mode_label = QLabel(self.tr("Состав контекста по умолчанию:"))
        self.allow_images_checkbox = QCheckBox(self.tr("Разрешить изображения"))
        self.images_hint = secondary_label(self)
        self.allow_artifacts_checkbox = QCheckBox(self.tr("Разрешить артефакты"))
        self.artifact_consent_checkbox = QCheckBox(
            self.tr("Запрашивать согласие на артефакты")
        )
        self.attachment_retention_combo = QComboBox()
        configure_combo(self.attachment_retention_combo)
        self.attachment_retention_combo.addItem(
            self.tr("Только метаданные"),
            "metadata_only",
        )
        self.attachment_retention_combo.addItem(
            self.tr("Хранить миниатюры"),
            "thumbnails",
        )
        self.attachment_retention_combo.addItem(
            self.tr("Хранить копии файлов"),
            "full_project_artifacts",
        )
        self.attachment_retention_label = QLabel(
            self.tr("Хранение вложений:")
        )
        self.redaction_report_checkbox = QCheckBox(
            self.tr("Показывать отчёт о скрытых данных")
        )
        common_layout.addRow(self.allow_images_checkbox)
        common_layout.addRow(self.payload_mode_label, self.payload_mode_combo)
        common_layout.addRow(self.images_hint)
        context_layout.addRow(self.allow_artifacts_checkbox)
        context_layout.addRow(self.artifact_consent_checkbox)
        context_layout.addRow(
            self.attachment_retention_label,
            self.attachment_retention_combo,
        )
        context_layout.addRow(self.redaction_report_checkbox)
        layout.addWidget(self.context_group)

        self.competence_group = QGroupBox(self.tr("Компетенции"))
        competence_layout = QFormLayout(self.competence_group)
        competence_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for key, label in self._competence_labels().items():
            checkbox = QCheckBox(label)
            self.competence_checkboxes[key] = checkbox
            competence_layout.addRow(checkbox)
        layout.addWidget(self.competence_group)

        self.policy_group = QGroupBox(self.tr("Действия"))
        policy_layout = QFormLayout(self.policy_group)
        policy_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.codegen_review_checkbox = QCheckBox(
            self.tr("Разрешить проверку результата Screph Code")
        )
        self.automation_execution_checkbox = QCheckBox(
            self.tr("Разрешить запуск автоматизации")
        )
        self.support_diagnostics_checkbox = QCheckBox(
            self.tr("Разрешить подготовку диагностики для поддержки")
        )
        self.cv_mode_plan_mutation_checkbox = QCheckBox(
            self.tr("Разрешить черновики планов обработки в предметных режимах")
        )
        self.cv_mode_review_checkbox = QCheckBox(
            self.tr("Разрешить черновики решений по кандидатам в предметных режимах")
        )
        self.cv_mode_export_checkbox = QCheckBox(
            self.tr("Разрешить черновики подтверждающих данных в предметных режимах")
        )
        self.runtime_dependency_checkbox = QCheckBox(
            self.tr("Разрешить действия с компонентами и средами")
        )
        self.tree_module_apply_checkbox = QCheckBox(
            self.tr("Разрешить применение модулей дерева")
        )
        self.update_actions_mode_combo = QComboBox()
        configure_combo(self.update_actions_mode_combo)
        self.update_actions_mode_combo.addItem(
            self.tr("Только объяснять"),
            "explain_only",
        )
        self.update_actions_mode_label = QLabel(
            self.tr("Действия обновления:")
        )
        self.i18n_actions_mode_combo = QComboBox()
        configure_combo(self.i18n_actions_mode_combo)
        self.i18n_actions_mode_combo.addItem(
            self.tr("Только открыть/объяснить"),
            "open_explain_only",
        )
        self.i18n_actions_mode_label = QLabel(
            self.tr("Действия перевода:")
        )
        policy_layout.addRow(self.codegen_review_checkbox)
        policy_layout.addRow(self.automation_execution_checkbox)
        policy_layout.addRow(self.support_diagnostics_checkbox)
        policy_layout.addRow(self.cv_mode_plan_mutation_checkbox)
        policy_layout.addRow(self.cv_mode_review_checkbox)
        policy_layout.addRow(self.cv_mode_export_checkbox)
        policy_layout.addRow(self.runtime_dependency_checkbox)
        policy_layout.addRow(self.tree_module_apply_checkbox)
        policy_layout.addRow(
            self.update_actions_mode_label,
            self.update_actions_mode_combo,
        )
        policy_layout.addRow(
            self.i18n_actions_mode_label,
            self.i18n_actions_mode_combo,
        )
        layout.addWidget(self.policy_group)

        self.llm_group = QGroupBox(self.tr("Назначения моделей"))
        llm_layout = QFormLayout(self.llm_group)
        llm_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.llm_routing_mode_combo = QComboBox()
        configure_combo(self.llm_routing_mode_combo)
        self.llm_routing_mode_combo.addItem(
            self.tr("Общий агент с ролями компетенций"),
            "shared_agent_competence_roles",
        )
        self.llm_routing_mode_label = QLabel(self.tr("Схема назначений:"))
        self.llm_default_role_combo = QComboBox()
        configure_combo(self.llm_default_role_combo)
        _populate_role_combo(self.llm_default_role_combo, self.tr)
        self.llm_default_role_label = QLabel(self.tr("Назначение по умолчанию:"))
        self.llm_role_combos: dict[str, QComboBox] = {}
        self.llm_role_labels: dict[str, QLabel] = {}
        llm_layout.addRow(self.llm_routing_mode_label, self.llm_routing_mode_combo)
        llm_layout.addRow(self.llm_default_role_label, self.llm_default_role_combo)
        for key, label in self._llm_competence_role_labels().items():
            combo = QComboBox()
            configure_combo(combo)
            _populate_role_combo(combo, self.tr)
            self.llm_role_combos[key] = combo
            role_label = QLabel(label)
            self.llm_role_labels[key] = role_label
            llm_layout.addRow(role_label, combo)
        layout.addWidget(self.llm_group)
        self.history_group = QGroupBox(self.tr("История"))
        history_layout = QFormLayout(self.history_group)
        history_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.mirror_history_checkbox = QCheckBox(
            self.tr("Зеркалировать историю рядом с проектом")
        )
        self.history_auto_save_docs_checkbox = QCheckBox(
            self.tr("Автоматически сохранять записи выполненных действий")
        )
        self.compress_images_control, self.archive_control = (
            NumericParamControl(
                _NumericParam(
                    name=name,
                    label=label,
                    kind="int",
                    default=default,
                    min_value=1,
                    max_value=3650,
                    step=1,
                    suffix=self.tr(" дн."),
                ),
                default,
                self,
            )
            for name, label, default in (
                ("agent_history_compress_images_after_days", self.tr("Сжимать изображения диалогов через"), 30),
                ("agent_history_archive_after_days", self.tr("Убирать диалоги в архив через"), 90),
            )
        )
        self.compress_images_label = QLabel(self)
        self.archive_label = QLabel(self)
        self.ageing_hint = secondary_label(self)
        self.dialogue_size_label = secondary_label(self)
        self._dialogue_space = None
        self._space_job = QtJobController(self)
        self._space_job.finished.connect(self._show_dialogue_space)
        history_layout.addRow(self.mirror_history_checkbox)
        history_layout.addRow(self.history_auto_save_docs_checkbox)
        common_layout.addRow(self.compress_images_label, self.compress_images_control)
        common_layout.addRow(self.archive_label, self.archive_control)
        common_layout.addRow(self.ageing_hint)
        common_layout.addRow(self.dialogue_size_label)
        self.voice_button = QPushButton(self.common_group)
        self.voice_button.setObjectName("agentVoiceSettings")
        self.voice_button.clicked.connect(self.voice_settings_requested)
        common_layout.addRow("", self.voice_button)
        self._retranslate_common()
        layout.addWidget(self.history_group)

        self.cv_group = QGroupBox(self.tr("Агент обработки"))
        cv_layout = QFormLayout(self.cv_group)
        cv_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.cv_auto_save_docs_checkbox = QCheckBox(
            self.tr("Сохранять записи шагов обработки")
        )
        self.cv_export_previews_checkbox = QCheckBox(
            self.tr("Включать изображения предпросмотра в экспорт обработки")
        )
        cv_layout.addRow(self.cv_auto_save_docs_checkbox)
        cv_layout.addRow(self.cv_export_previews_checkbox)
        layout.addWidget(self.cv_group)
        layout.addStretch()

        self.skills_tab = AgentSkillsSettingsTab(self.settings_manager, self.tabs)
        self.action_permissions = ActionPermissionsWidget(self.tabs)
        self.tabs.addTab(self.action_permissions, self.tr("Доступ к действиям"))
        self.action_permissions.changed.connect(self._on_settings_changed)
        self.tabs.addTab(self.skills_tab, self.tr("Навыки"))
        self._connect_change_signals()

    def _connect_change_signals(self) -> None:
        self.action_display_mode_combo.currentIndexChanged.connect(self._on_settings_changed)
        self.screph_agent.changed.connect(self._on_settings_changed)
        for checkbox in (
            self.long_tasks_workspace_checkbox,
            self.action_timeline_checkbox,
            self.context_chips_checkbox,
            self.cost_usage_checkbox,
            self.allow_images_checkbox,
            self.allow_artifacts_checkbox,
            self.artifact_consent_checkbox,
            self.redaction_report_checkbox,
            self.codegen_review_checkbox,
            self.automation_execution_checkbox,
            self.support_diagnostics_checkbox,
            self.cv_mode_plan_mutation_checkbox,
            self.cv_mode_review_checkbox,
            self.cv_mode_export_checkbox,
            self.runtime_dependency_checkbox,
            self.tree_module_apply_checkbox,
            self.mirror_history_checkbox,
            self.history_auto_save_docs_checkbox,
            self.cv_auto_save_docs_checkbox,
            self.cv_export_previews_checkbox,
            *self.competence_checkboxes.values(),
        ):
            checkbox.stateChanged.connect(self._on_settings_changed)
        self.activation_mode_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.proactive_priority_control.valueChanged.connect(
            self._on_settings_changed
        )
        self.proactive_cooldown_control.valueChanged.connect(
            self._on_settings_changed
        )
        self.proactive_snooze_control.valueChanged.connect(
            self._on_settings_changed
        )
        self.repeat_escalation_control.valueChanged.connect(
            self._on_settings_changed
        )
        self.repeat_boost_control.valueChanged.connect(
            self._on_settings_changed
        )
        self.payload_mode_combo.currentIndexChanged.connect(self._on_settings_changed)
        self.attachment_retention_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.workspace_default_view_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.update_actions_mode_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.i18n_actions_mode_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.llm_routing_mode_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.llm_default_role_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        for combo in self.llm_role_combos.values():
            combo.currentIndexChanged.connect(self._on_settings_changed)
        self.compress_images_control.valueChanged.connect(self._on_settings_changed)
        self.archive_control.valueChanged.connect(self._on_settings_changed)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        for signal, button in ((self.external_connection_requested, self.external_connection_button),
                               (self.llm_settings_requested, self.screph_agent.models_button),
                               (self.voice_settings_requested, self.voice_button)):
            button.setVisible(self.isSignalConnected(QMetaMethod.fromSignal(signal)))
        self.screph_agent.refresh()
        self.connected_agents.refresh()
        if not self._space_job.is_running:
            self._space_job.start("agent.dialogues.space", lambda _request, _token: _saved_dialogue_space())

    def _show_dialogue_space(self, result) -> None:
        self._dialogue_space = result.value if result.ok else None
        self._retranslate_common()

    def _retranslate_common(self) -> None:
        self.common_group.setTitle(self.tr("Общее для агентов"))
        self.images_hint.setText(self.tr(
            "Агент получает изображения, когда они разрешены и входят в состав контекста. Подключённый агент должен "
            "ещё запросить их, когда открывает задачу."))
        self.voice_button.setText(self.tr("Настройки голосового ввода…"))
        self.compress_images_label.setText(self.tr("Сжимать изображения диалогов через:"))
        self.archive_label.setText(self.tr("Убирать диалоги в архив через:"))
        self.ageing_hint.setText(self.tr(
            "Срок считается от последнего сообщения или открытия диалога. Диалог из архива остаётся в истории "
            "и возвращается щелчком. Программа сама диалоги не удаляет. Журнал действий агента, это не диалоги, "
            "хранится {days} дней.").format(days=ACTION_JOURNAL_DAYS))
        space = self._dialogue_space
        if space is None or space.live_bytes is None:
            text = self.tr("Сколько места занимают диалоги, станет известно после первой проверки в фоне.")
        else:
            text = self.tr("Диалоги занимают примерно {live} ГБ, архив {archive} ГБ.").format(
                live=QLocale().toString(space.live_bytes / 2**30, "f", 2),
                archive=QLocale().toString(space.archive_bytes / 2**30, "f", 2))
        self.dialogue_size_label.setText(text)

    def _load_settings(self):
        self.action_permissions.load(self.settings_manager.get_setting("ai_agent.policy.denied_actions", []))
        self.permissions.load_settings()
        self.connected_agents.refresh()
        self._apply_view_model(
            AIAgentSettingsViewModel.load(self.settings_manager)
        )

    def _apply_view_model(self, view_model: AIAgentSettingsViewModel):
        blockers = [
            QSignalBlocker(widget)
            for widget in (
                self.activation_mode_combo,
                self.action_display_mode_combo,
                self.proactive_priority_control,
                self.proactive_cooldown_control,
                self.proactive_snooze_control,
                self.repeat_escalation_control,
                self.repeat_boost_control,
                self.long_tasks_workspace_checkbox,
                self.workspace_default_view_combo,
                self.action_timeline_checkbox,
                self.context_chips_checkbox,
                self.cost_usage_checkbox,
                self.payload_mode_combo,
                self.allow_images_checkbox,
                self.allow_artifacts_checkbox,
                self.artifact_consent_checkbox,
                self.attachment_retention_combo,
                self.redaction_report_checkbox,
                self.codegen_review_checkbox,
                self.automation_execution_checkbox,
                self.support_diagnostics_checkbox,
                self.cv_mode_plan_mutation_checkbox,
                self.cv_mode_review_checkbox,
                self.cv_mode_export_checkbox,
                self.runtime_dependency_checkbox,
                self.tree_module_apply_checkbox,
                self.update_actions_mode_combo,
                self.i18n_actions_mode_combo,
                self.llm_routing_mode_combo,
                self.llm_default_role_combo,
                self.mirror_history_checkbox,
                self.history_auto_save_docs_checkbox,
                self.cv_auto_save_docs_checkbox,
                self.cv_export_previews_checkbox,
                *self.competence_checkboxes.values(),
                *self.llm_role_combos.values(),
            )
        ]
        _ = blockers
        self.screph_agent.show_values(view_model)
        _set_combo_data(self.activation_mode_combo, view_model.activation_mode)
        self.proactive_priority_control.set_value(
            view_model.proactive_min_priority
        )
        self.proactive_cooldown_control.set_value(
            view_model.proactive_cooldown_seconds
        )
        self.proactive_snooze_control.set_value(
            view_model.proactive_snooze_minutes
        )
        self.repeat_escalation_control.set_value(
            view_model.proactive_repeat_escalation_count
        )
        self.repeat_boost_control.set_value(
            view_model.proactive_repeat_priority_boost
        )
        _set_combo_data(self.action_display_mode_combo, view_model.action_display_mode)
        self.long_tasks_workspace_checkbox.setChecked(
            view_model.open_long_tasks_in_workspace
        )
        _set_combo_data(
            self.workspace_default_view_combo,
            view_model.workspace_default_view,
        )
        self.action_timeline_checkbox.setChecked(
            view_model.workspace_show_action_timeline
        )
        self.context_chips_checkbox.setChecked(
            view_model.workspace_show_context_chips
        )
        self.cost_usage_checkbox.setChecked(view_model.workspace_show_cost_usage)
        _set_combo_data(self.payload_mode_combo, view_model.context_payload_mode)
        self.allow_images_checkbox.setChecked(view_model.allow_images)
        self.allow_artifacts_checkbox.setChecked(view_model.allow_artifacts)
        self.artifact_consent_checkbox.setChecked(
            view_model.require_artifact_consent
        )
        _set_combo_data(
            self.attachment_retention_combo,
            view_model.attachment_retention_mode,
        )
        self.redaction_report_checkbox.setChecked(view_model.show_redaction_report)
        competencies = view_model.competencies_map
        for key, checkbox in self.competence_checkboxes.items():
            checkbox.setChecked(bool(competencies.get(key, True)))
        self.codegen_review_checkbox.setChecked(view_model.codegen_review_enabled)
        self.automation_execution_checkbox.setChecked(
            view_model.automation_execution_enabled
        )
        self.support_diagnostics_checkbox.setChecked(
            view_model.support_prepare_diagnostics_enabled
        )
        self.cv_mode_plan_mutation_checkbox.setChecked(
            view_model.cv_mode_plan_mutation_enabled
        )
        self.cv_mode_review_checkbox.setChecked(view_model.cv_mode_review_enabled)
        self.cv_mode_export_checkbox.setChecked(view_model.cv_mode_export_enabled)
        self.runtime_dependency_checkbox.setChecked(
            view_model.runtime_dependency_execute_enabled
        )
        self.tree_module_apply_checkbox.setChecked(view_model.tree_module_apply_enabled)
        _set_combo_data(
            self.update_actions_mode_combo,
            view_model.update_actions_mode,
        )
        _set_combo_data(
            self.i18n_actions_mode_combo,
            view_model.i18n_actions_mode,
        )
        _set_combo_data(self.llm_routing_mode_combo, view_model.llm_routing_mode)
        _set_combo_data(self.llm_default_role_combo, view_model.llm_default_role)
        llm_roles = view_model.llm_competence_roles_map
        for key, combo in self.llm_role_combos.items():
            _set_combo_data(combo, llm_roles.get(key, DEFAULT_LLM_COMPETENCE_ROLES[key]))
        self.mirror_history_checkbox.setChecked(view_model.mirror_project_history)
        self.history_auto_save_docs_checkbox.setChecked(
            view_model.history_auto_save_turn_docs
        )
        self.compress_images_control.set_value(view_model.compress_images_after_days)
        self.archive_control.set_value(view_model.archive_after_days)
        self.cv_auto_save_docs_checkbox.setChecked(view_model.cv_auto_save_turn_docs)
        self.cv_export_previews_checkbox.setChecked(
            view_model.cv_export_include_previews
        )

    def _on_settings_changed(self, *_args):
        if self._loading:
            return
        self.settings_changed.emit(self.get_settings())

    def _open_mcp_practice(self):
        from .ui.mcp_practice import open_mcp_practice

        open_mcp_practice(self.window(), self.settings_manager)

    def get_settings(self) -> dict:
        settings = self._current_view_model().to_settings_dict()
        settings["ai_agent"]["policy"]["denied_actions"] = self.action_permissions.denied_actions()
        return settings

    def load_config(self, _config_data=None) -> None:
        self._loading = True
        try:
            self._load_settings()
            self.skills_tab.load_config({})
        finally:
            self._loading = False

    def get_config(self) -> dict:
        return self.get_settings()

    def open_section(self, section: str) -> bool:
        pages = {"settings": self.settings_page, "skills": self.skills_tab,
                 "actions": self.action_permissions}
        page = pages.get(section)
        if page is None:
            return False
        self.tabs.setCurrentWidget(page)
        return True

    def cleanup(self) -> None:
        self.skills_tab.cleanup()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "skills_tab"):
            self.retranslate_ui()
        super().changeEvent(event)

    def _current_view_model(self) -> AIAgentSettingsViewModel:
        return AIAgentSettingsViewModel(
            action_display_mode=str(self.action_display_mode_combo.currentData()),
            **self.screph_agent.values(),
            activation_mode=str(
                self.activation_mode_combo.currentData() or "button_only"
            ),
            proactive_min_priority=int(self.proactive_priority_control.value()),
            proactive_cooldown_seconds=int(
                self.proactive_cooldown_control.value()
            ),
            proactive_snooze_minutes=int(self.proactive_snooze_control.value()),
            proactive_repeat_escalation_count=int(
                self.repeat_escalation_control.value()
            ),
            proactive_repeat_priority_boost=int(
                self.repeat_boost_control.value()
            ),
            open_long_tasks_in_workspace=(
                self.long_tasks_workspace_checkbox.isChecked()
            ),
            workspace_default_view=str(
                self.workspace_default_view_combo.currentData() or "chat_actions"
            ),
            workspace_show_action_timeline=(
                self.action_timeline_checkbox.isChecked()
            ),
            workspace_show_context_chips=self.context_chips_checkbox.isChecked(),
            workspace_show_cost_usage=self.cost_usage_checkbox.isChecked(),
            context_payload_mode=str(
                self.payload_mode_combo.currentData() or "text_only"
            ),
            allow_images=self.allow_images_checkbox.isChecked(),
            allow_artifacts=self.allow_artifacts_checkbox.isChecked(),
            require_artifact_consent=self.artifact_consent_checkbox.isChecked(),
            attachment_retention_mode=str(
                self.attachment_retention_combo.currentData() or "metadata_only"
            ),
            show_redaction_report=self.redaction_report_checkbox.isChecked(),
            codegen_review_enabled=self.codegen_review_checkbox.isChecked(),
            automation_execution_enabled=self.automation_execution_checkbox.isChecked(),
            support_prepare_diagnostics_enabled=(
                self.support_diagnostics_checkbox.isChecked()
            ),
            cv_mode_plan_mutation_enabled=(
                self.cv_mode_plan_mutation_checkbox.isChecked()
            ),
            cv_mode_review_enabled=self.cv_mode_review_checkbox.isChecked(),
            cv_mode_export_enabled=self.cv_mode_export_checkbox.isChecked(),
            runtime_dependency_execute_enabled=(
                self.runtime_dependency_checkbox.isChecked()
            ),
            tree_module_apply_enabled=self.tree_module_apply_checkbox.isChecked(),
            update_actions_mode=str(
                self.update_actions_mode_combo.currentData() or "explain_only"
            ),
            i18n_actions_mode=str(
                self.i18n_actions_mode_combo.currentData() or "open_explain_only"
            ),
            llm_routing_mode=str(
                self.llm_routing_mode_combo.currentData()
                or "shared_agent_competence_roles"
            ),
            llm_default_role=str(
                self.llm_default_role_combo.currentData() or "agent"
            ),
            llm_competence_roles={
                key: str(combo.currentData() or DEFAULT_LLM_COMPETENCE_ROLES[key])
                for key, combo in self.llm_role_combos.items()
            },
            mirror_project_history=self.mirror_history_checkbox.isChecked(),
            history_auto_save_turn_docs=(
                self.history_auto_save_docs_checkbox.isChecked()
            ),
            compress_images_after_days=int(self.compress_images_control.value()),
            archive_after_days=int(self.archive_control.value()),
            cv_auto_save_turn_docs=self.cv_auto_save_docs_checkbox.isChecked(),
            cv_export_include_previews=(
                self.cv_export_previews_checkbox.isChecked()
            ),
            competencies={
                key: checkbox.isChecked()
                for key, checkbox in self.competence_checkboxes.items()
            },
        )

    def retranslate_ui(self):
        self.tabs.setTabText(self.tabs.indexOf(self.action_permissions), self.tr("Доступ к действиям"))
        self.action_permissions.retranslate_ui()
        self.screph_agent.retranslate_ui()
        self.connected_agents.retranslate_ui()
        self.proactive_group.setTitle(self.tr("Автоподсказки"))
        self.proactive_hint_label.setText(self.tr("Действуют в режиме запуска «Проактивно»."))
        self.tabs.setTabText(self.tabs.indexOf(self.settings_page), self.tr("Настройки"))
        self.tabs.setTabText(self.tabs.indexOf(self.skills_tab), self.tr("Навыки"))
        self.tabs.setAccessibleName(self.tr("Настройки агентов"))
        self.skills_tab.retranslate_ui()
        self.permissions.retranslate_ui()
        self.action_display_mode_label.setText(self.tr("Показ действий агента:"))
        from .action_display_modes import action_display_mode_label, action_display_modes_tooltip
        from .settings_schema import ACTION_DISPLAY_MODES
        for mode in ACTION_DISPLAY_MODES:
            _set_combo_text(self.action_display_mode_combo, mode, action_display_mode_label(mode))
        self.action_display_mode_combo.setAccessibleName(self.tr("Показ действий агента"))
        self.action_display_mode_combo.setToolTip(action_display_modes_tooltip())
        self.general_group.setTitle(self.tr("Запуск"))
        self.activation_mode_label.setText(self.tr("Режим запуска:"))
        self.proactive_priority_label.setText(
            self.tr("Минимальный приоритет подсказки:")
        )
        self.proactive_cooldown_label.setText(
            self.tr("Пауза между автоподсказками:")
        )
        self.proactive_snooze_label.setText(
            self.tr("Отложить автоподсказки на:")
        )
        self.repeat_escalation_label.setText(
            self.tr("Повышать повторяющуюся подсказку после:")
        )
        self.repeat_boost_label.setText(
            self.tr("Прирост приоритета повтора:")
        )
        _set_combo_text(
            self.activation_mode_combo,
            "proactive",
            self.tr("Проактивно"),
        )
        _set_combo_text(
            self.activation_mode_combo,
            "button_only",
            self.tr("Только кнопка"),
        )
        self.workspace_group.setTitle(self.tr("Окно агента"))
        self.long_tasks_workspace_checkbox.setText(
            self.tr("Открывать длинные запросы в рабочем окне")
        )
        self.workspace_default_view_label.setText(
            self.tr("Вид рабочего окна по умолчанию:")
        )
        _set_combo_text(
            self.workspace_default_view_combo,
            "chat_actions",
            self.tr("Диалог и действия"),
        )
        _set_combo_text(
            self.workspace_default_view_combo,
            "timeline",
            self.tr("Хронология"),
        )
        _set_combo_text(
            self.workspace_default_view_combo,
            "artifacts",
            self.tr("Артефакты"),
        )
        self.action_timeline_checkbox.setText(
            self.tr("Показывать хронологию действий")
        )
        self.context_chips_checkbox.setText(self.tr("Показывать метки выбранного контекста"))
        self.cost_usage_checkbox.setText(self.tr("Показывать стоимость и потребление"))
        self.context_group.setTitle(self.tr("Контекст"))
        self.payload_mode_label.setText(self.tr("Состав контекста по умолчанию:"))
        _set_combo_text(self.payload_mode_combo, "text_only", self.tr("Только текст"))
        _set_combo_text(
            self.payload_mode_combo,
            "text_with_images",
            self.tr("Текст и изображения"),
        )
        _set_combo_text(
            self.payload_mode_combo,
            "text_with_artifacts",
            self.tr("Текст и артефакты"),
        )
        _set_combo_text(
            self.payload_mode_combo,
            "selected_full_context",
            self.tr("Полный выбранный контекст"),
        )
        self.allow_images_checkbox.setText(self.tr("Разрешить изображения"))
        self.allow_artifacts_checkbox.setText(self.tr("Разрешить артефакты"))
        self.artifact_consent_checkbox.setText(
            self.tr("Запрашивать согласие на артефакты")
        )
        self.attachment_retention_label.setText(self.tr("Хранение вложений:"))
        _set_combo_text(
            self.attachment_retention_combo,
            "metadata_only",
            self.tr("Только метаданные"),
        )
        _set_combo_text(
            self.attachment_retention_combo,
            "thumbnails",
            self.tr("Хранить миниатюры"),
        )
        _set_combo_text(
            self.attachment_retention_combo,
            "full_project_artifacts",
            self.tr("Хранить копии файлов"),
        )
        self.redaction_report_checkbox.setText(
            self.tr("Показывать отчёт о скрытых данных")
        )
        self.competence_group.setTitle(self.tr("Компетенции"))
        for key, label in self._competence_labels().items():
            self.competence_checkboxes[key].setText(label)
        self.policy_group.setTitle(self.tr("Действия"))
        self.codegen_review_checkbox.setText(self.tr("Разрешить проверку результата Screph Code"))
        self.automation_execution_checkbox.setText(
            self.tr("Разрешить запуск автоматизации")
        )
        self.support_diagnostics_checkbox.setText(
            self.tr("Разрешить подготовку диагностики для поддержки")
        )
        self.cv_mode_plan_mutation_checkbox.setText(
            self.tr("Разрешить черновики планов обработки в предметных режимах")
        )
        self.cv_mode_review_checkbox.setText(
            self.tr("Разрешить черновики решений по кандидатам в предметных режимах")
        )
        self.cv_mode_export_checkbox.setText(
            self.tr("Разрешить черновики подтверждающих данных в предметных режимах")
        )
        self.runtime_dependency_checkbox.setText(
            self.tr("Разрешить действия с компонентами и средами")
        )
        self.tree_module_apply_checkbox.setText(
            self.tr("Разрешить применение модулей дерева")
        )
        self.update_actions_mode_label.setText(self.tr("Действия обновления:"))
        _set_combo_text(
            self.update_actions_mode_combo,
            "explain_only",
            self.tr("Только объяснять"),
        )
        self.i18n_actions_mode_label.setText(self.tr("Действия перевода:"))
        _set_combo_text(
            self.i18n_actions_mode_combo,
            "open_explain_only",
            self.tr("Только открыть/объяснить"),
        )
        self.llm_group.setTitle(self.tr("Назначения моделей"))
        self.llm_routing_mode_label.setText(self.tr("Схема назначений:"))
        _set_combo_text(
            self.llm_routing_mode_combo,
            "shared_agent_competence_roles",
            self.tr("Общий агент с ролями компетенций"),
        )
        self.llm_default_role_label.setText(self.tr("Назначение по умолчанию:"))
        _refresh_role_combo_texts(self.llm_default_role_combo, self.tr)
        for combo in self.llm_role_combos.values():
            _refresh_role_combo_texts(combo, self.tr)
        for key, label in self._llm_competence_role_labels().items():
            widget = self.llm_role_labels.get(key)
            if widget is not None:
                widget.setText(label)
        self.history_group.setTitle(self.tr("История"))
        self.mirror_history_checkbox.setText(
            self.tr("Зеркалировать историю рядом с проектом")
        )
        self.history_auto_save_docs_checkbox.setText(
            self.tr("Автоматически сохранять записи выполненных действий")
        )
        self._retranslate_common()
        self.cv_group.setTitle(self.tr("Агент обработки"))
        self.cv_auto_save_docs_checkbox.setText(self.tr("Сохранять записи шагов обработки"))
        self.cv_export_previews_checkbox.setText(
            self.tr("Включать изображения предпросмотра в экспорт обработки")
        )

    def _competence_labels(self) -> dict[str, str]:
        return {
            "application": self.tr("Окна и текстовые документы"),
            "canvas": self.tr("Холст и области"),
            "cv": self.tr("Агент обработки"),
            "codegen": self.tr("Screph Code"),
            "voice": self.tr("Диагностика голосового ввода"),
            "capture": self.tr("Захват и таймлайн"),
            "tree_modules": self.tr("Модули дерева и экспорт"),
            "automation": self.tr("Среда выполнения автоматизации"),
            "settings_dependencies": self.tr("Настройки и зависимости"),
            "account_crash_support": self.tr("Аккаунт и отчёты о сбоях"),
            "i18n_docs": self.tr("Переводы и документация"),
            "model_training": self.tr("Помощник обучения моделей"),
            "demonstrations": self.tr("Учебные демонстрации"),
        }

    def _llm_competence_role_labels(self) -> dict[str, str]:
        return {
            "cv": self.tr("Для обработки:"),
            "codegen": self.tr("Для Screph Code:"),
            "settings": self.tr("Для настроек:"),
            "capture": self.tr("Для захвата:"),
            "automation": self.tr("Для автоматизации:"),
        }


def _set_combo_data(combo: QComboBox, value: str) -> None:
    index = combo.findData(str(value or ""))
    combo.setCurrentIndex(max(0, index))


def _set_combo_text(combo: QComboBox, data: str, text: str) -> None:
    index = combo.findData(str(data or ""))
    if index >= 0:
        combo.setItemText(index, text)


def _populate_role_combo(combo: QComboBox, translator) -> None:
    for role in ROLE_KEYS:
        combo.addItem(_role_label(role, translator), role)


def _refresh_role_combo_texts(combo: QComboBox, translator) -> None:
    for role in ROLE_KEYS:
        _set_combo_text(combo, role, _role_label(role, translator))


def _role_label(role: str, translator) -> str:
    labels = {
        "agent": translator("Агент"),
        "canvas": translator("Холст"),
        "cv": translator("CV"),
        "codegen": translator("Screph Code"),
        "semantic_selection": translator(QCoreApplication.translate(
            "AgentMessages",
            "Семантика выделения",
        )),
        "capture": translator("Захват"),
        "tree_modules": translator(QCoreApplication.translate("AgentMessages", "Модули дерева")),
        "automation": translator("Автоматизация"),
        "settings_dependencies": translator("Настройки и зависимости"),
        "support": translator(QCoreApplication.translate("AgentMessages", "Поддержка")),
        "i18n_docs": translator(QCoreApplication.translate(
            "AgentMessages",
            "Переводы и документация",
        )),
    }
    return labels.get(role, str(role))
