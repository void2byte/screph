"""Dedicated shared-agent skills settings; preview context never changes program mode."""
from copy import deepcopy
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QLayout, QVBoxLayout, QWidget

from application_test_lab.context_help import DemoHelpButton
from gui.base_tab import BaseTab
from gui.agent_skills_settings_policy import MODE_IDS, SkillPolicyEditor, SkillRuleEditor
from screen_selector.program_mode_presentation import program_mode_display_name
from ui_common.agent_skills_view import SkillsBrowser
from settings_modules.change_history import user_settings_change
from settings_modules.skills_browser_ports import skills_browser_ports


class AgentSkillsSettingsTab(BaseTab):
    settings_changed = Signal()

    def __init__(self, settings_manager, parent=None, *, project_path_getter=None, service_factory=None):
        super().__init__(parent, settings_manager=settings_manager)
        self.setObjectName("agentSkillsSettingsTab")
        page = QScrollArea(self)  # the agents' window shows these settings in a side panel too
        page.setWidgetResizable(True)
        page.setFrameShape(QScrollArea.Shape.NoFrame)
        page.setWidget(QWidget(page))
        self.layout.addWidget(page)
        self.layout = QVBoxLayout(page.widget())
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.settings_manager = settings_manager
        self._project_path_getter = project_path_getter or (lambda: "")
        if service_factory is None:
            from runtime.agent_skills import SkillLibrary
            service_factory = SkillLibrary
        self._service_factory = service_factory
        self._loading = True
        self._skill = None
        self._rule_baseline = {}
        self._retained_rule = None
        self.policy_editor = SkillPolicyEditor(self)
        self.layout.addWidget(self.policy_editor)
        context = QHBoxLayout()
        self.agent_label = QLabel(self)
        self.agent_combo = QComboBox(self)
        self.agent_combo.setObjectName("agentSkillsPreviewAgent")
        for agent in ("assistant", "code"):
            self.agent_combo.addItem("", agent)
        self.mode_label = QLabel(self)
        self.mode_combo = QComboBox(self)
        self.mode_combo.setObjectName("agentSkillsPreviewMode")
        self.mode_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(18)
        self.mode_combo.addItem("", None)
        for mode in MODE_IDS:
            self.mode_combo.addItem("", mode)
        self.agent_label.setBuddy(self.agent_combo)
        self.mode_label.setBuddy(self.mode_combo)
        context.addWidget(self.agent_label)
        context.addWidget(self.agent_combo)
        context.addWidget(self.mode_label)
        # The themed combo has a maximum width. Alone with a stretch factor it
        # floated in the middle of the free space; the trailing stretch takes
        # what the combo cannot use and keeps it next to its caption.
        context.addWidget(self.mode_combo, 1)
        context.addStretch(1)
        self.demo_help = DemoHelpButton("agent-skills", settings_manager, self)
        context.addWidget(self.demo_help)
        self.layout.addLayout(context)
        self.context_note = QLabel(self)
        self.context_note.setWordWrap(True)
        self.apply_note = QLabel(self)
        self.apply_note.setWordWrap(True)
        self.layout.addWidget(self.context_note)
        self._service = self._make_service()
        self.browser = SkillsBrowser(self._service, self, ports=skills_browser_ports())
        self.browser.profile_note.hide()
        self.browser.use_button.hide()
        self.browser.create_button.hide()
        self.browser.close_button.hide()
        self.rule_toggle = QPushButton(self.browser)
        self.rule_toggle.setObjectName("agentSkillRuleExpand")
        self.rule_toggle.setCheckable(True)
        self.browser.detail_layout.addWidget(self.rule_toggle)
        self.rule_editor = SkillRuleEditor(self.browser)
        self.rule_editor.layout().setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.rule_scroll = QScrollArea(self.browser)
        self.rule_scroll.setObjectName("agentSkillRuleScroll")
        self.rule_scroll.setWidgetResizable(True)
        self.rule_scroll.setWidget(self.rule_editor)
        self.browser.detail_layout.addWidget(self.rule_scroll)
        self.rule_scroll.hide()
        self.rule_toggle.toggled.connect(self.rule_scroll.setVisible)
        self.layout.addWidget(self.browser, 1)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("agentSkillsSettingsError")
        self.error_label.setWordWrap(True)
        self.layout.addWidget(self.apply_note)
        self.layout.addWidget(self.error_label)
        self.policy_editor.policy_changed.connect(self._set_policy)
        self.agent_combo.currentIndexChanged.connect(self._change_context)
        self.mode_combo.currentIndexChanged.connect(self._change_context)
        self.browser.selection_changed.connect(self._select_skill)
        self.browser.catalog_changed.connect(self._catalog_loaded)
        self.rule_editor.apply_requested.connect(self._set_rule)
        self.rule_editor.reset_requested.connect(self._reset_rule)
        self.load_config({})
        self.retranslate_ui()
        self._loading = False

    def _make_service(self):
        return self._service_factory(self.settings_manager, project_path=str(self._project_path_getter() or ""), agent=self.agent_combo.currentData(), program_mode=self.mode_combo.currentData())

    def load_config(self, config_data):
        self._loading = True
        try:
            self.policy_editor.load(self._service.policy_settings())
            self.error_label.clear()
        except Exception as exc:
            self._show_error(exc)
        finally:
            self._loading = False
        self._change_context()

    def get_config(self):
        # Only explicit user controls write. MainWindow's Save does not invent edits.
        return self._service.policy_settings()

    def _change_context(self, *_):
        if self._loading:
            return
        try:
            self._service = self._make_service()
            self.browser.set_service(self._service)
            self.retranslate_context()
        except Exception as exc:
            self._show_error(exc)

    def _select_skill(self, skill):
        if not skill and self._retained_rule:
            return
        self._skill = skill
        try:
            rule = self._service.get_rule(skill["id"]) if skill else {}
            self._rule_baseline = deepcopy(rule)
            if self._retained_rule and skill and skill["id"] == self._retained_rule[0]:
                rule = self._retained_rule[1]
            self._retained_rule = None
            self.rule_editor.load(skill, rule)
        except Exception as exc:
            self.rule_editor.setEnabled(False)
            self._show_error(exc)

    def _catalog_loaded(self):
        if self._retained_rule and self.browser._current() is None:
            self._retained_rule = None
            self._select_skill(None)

    def refresh_policy_catalog(self):
        """Refresh derived availability while retaining a selected rule draft."""
        if self._skill and self.rule_editor.rule() != self._rule_baseline:
            self._retained_rule = (self._skill["id"], deepcopy(self.rule_editor.rule()))
        self.browser.set_service(self._service)

    def rule_values(self):
        rules = deepcopy(self._service.policy_settings()["rules"])
        if self._skill and self.rule_editor.rule() != self._rule_baseline:
            rules[self._skill["id"]] = deepcopy(self.rule_editor.rule())
        return rules

    def project_rules(self, rules):
        if self._skill:
            self._rule_baseline = deepcopy(rules.get(self._skill["id"], {}))
            self._retained_rule = None
            self.rule_editor.load(self._skill, self._rule_baseline)

    def _set_policy(self, key, value):
        try:
            with user_settings_change(label=self.tr("Настройки навыков")):
                self._service.set_policy(key, value)
            self.error_label.clear()
            self.refresh_policy_catalog()
            self.retranslate_context()
            self.settings_changed.emit()
        except Exception as exc:
            self._show_error(exc)
            self.policy_editor.load(self._service.policy_settings())

    def _set_rule(self, rule):
        if self._skill:
            self._mutate_rule(lambda: self._service.set_rule(self._skill["id"], rule))

    def _reset_rule(self):
        if self._skill:
            self._mutate_rule(lambda: self._service.reset_rule(self._skill["id"]))

    def _mutate_rule(self, operation):
        try:
            with user_settings_change(label=self.tr("Индивидуальное правило навыка")):
                operation()
            self.project_rules(self._service.policy_settings()["rules"])
            self.error_label.clear()
            self.refresh_policy_catalog()
            self.settings_changed.emit()
        except Exception as exc:
            self._show_error(exc)

    def _show_error(self, exc):
        self.error_label.setText(self.tr("Не удалось изменить настройки навыков: {error}").format(error=str(exc)))

    def retranslate_context(self):
        if self._service.project_path:
            self.context_note.setText(self.tr("Просмотр каталога выбранного проекта: {path}. Выбор типа задачи и режима здесь меняет только просмотр.").format(path=self._service.project_path))
        else:
            self.context_note.setText(self.tr("Встроенные навыки и навыки выбранного профиля Codex. Навыки проекта также доступны в его чате. Выбор типа задачи и режима здесь меняет только просмотр."))
        if self._service.policy_settings()["agent_policy"] == "shared":
            self.context_note.setText(self.context_note.text() + " " + self.tr("Действует настройка «Все навыки»: фильтр по типу задачи отключён."))

    def retranslate_ui(self):
        # BaseTab may receive a language event during construction.
        if not hasattr(self, "browser"):
            return
        loading = self._loading
        self._loading = True
        try:
            self.demo_help.retranslate_ui()
            self.policy_editor.retranslate_ui()
            self.rule_editor.retranslate_ui()
            self.rule_toggle.setText(self.tr("Индивидуальное правило"))
            self.rule_toggle.setAccessibleName(self.rule_toggle.text())
            self.rule_toggle.setToolTip(self.tr("Показать или скрыть включение, режимы и типы задач для выбранного навыка"))
            selected_id = self._skill["id"] if self._skill else None
            draft = self.rule_editor.rule() if self._skill else {}
            self.browser.retranslate_ui()
            if self._skill and self._skill["id"] == selected_id:
                self.rule_editor.load(self._skill, draft)
            self.agent_label.setText(self.tr("Тип задачи"))
            self.mode_label.setText(self.tr("Режим"))
            self.agent_combo.setItemText(0, self.tr("Работа в основном интерфейсе"))
            self.agent_combo.setItemText(1, self.tr("Работа с кодом"))
            self.mode_combo.setItemText(0, self.tr("Текущий режим программы"))
            for index, mode in enumerate(MODE_IDS, 1):
                self.mode_combo.setItemText(index, program_mode_display_name(mode))
            self.agent_combo.setAccessibleName(self.agent_label.text())
            self.mode_combo.setAccessibleName(self.mode_label.text())
            self.retranslate_context()
            self.apply_note.setText(self.tr("Изменения действуют со следующего запроса. Чтение навыков в текущем запросе прекращается после смены правил; уже переданный модели текст остаётся в её контексте."))
        finally:
            self._loading = loading

    def cleanup(self):
        self.browser.stop()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)
