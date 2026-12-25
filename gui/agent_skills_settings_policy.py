"""Editors for skill policy and individual assignment; persistence stays in the service."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from screen_selector.program_mode import ProgramMode
from screen_selector.program_mode_presentation import program_mode_display_name

MODE_IDS = tuple(mode.value for mode in ProgramMode)
SOURCES = ("builtin", "repo", "user", "system", "admin")


class SkillPolicyEditor(QGroupBox):
    policy_changed = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = True
        self.combos = {}
        self.labels = {}
        self.source_checks = {}
        form = QFormLayout(self)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for key, values in (
            ("mode_policy", ("follow_program", "all")),
            ("agent_policy", ("shared", "specialized", "assistant_includes_code")),
            ("unclassified_policy", ("general_only", "all_modes")),
        ):
            combo = QComboBox(self)
            combo.setObjectName("agentSkillsPolicy_" + key)
            for value in values:
                combo.addItem(value, value)
            # Word-wrapped captions let the form squeeze its caption column to
            # two-line labels; WrapLongRows already handles a narrow page.
            label = QLabel(self)
            label.setBuddy(combo)
            form.addRow(label, combo)
            self.combos[key], self.labels[key] = combo, label
            combo.currentIndexChanged.connect(lambda _index, k=key: self._change(k))
        sources = QWidget(self)
        row = QGridLayout(sources)
        row.setContentsMargins(0, 0, 0, 0)
        for index, source in enumerate(SOURCES):
            check = QCheckBox(sources)
            check.setObjectName("agentSkillsSource_" + source)
            check.toggled.connect(self._sources_changed)
            self.source_checks[source] = check
            row.addWidget(check, index // 3, index % 3)
        # Keep the source checkboxes together instead of spreading three
        # columns over the whole page width.
        row.setColumnStretch(3, 1)
        self.sources_label = QLabel(self)
        form.addRow(self.sources_label, sources)
        self.retranslate_ui()
        self._loading = False

    def load(self, values):
        self._loading = True
        try:
            for key, combo in self.combos.items():
                combo.setCurrentIndex(combo.findData(values[key]))
            for source, check in self.source_checks.items():
                check.setChecked(source in values["sources"])
        finally:
            self._loading = False

    def _change(self, key):
        if not self._loading:
            self.policy_changed.emit(key, self.combos[key].currentData())

    def _sources_changed(self):
        if not self._loading:
            self.policy_changed.emit("sources", [key for key, check in self.source_checks.items() if check.isChecked()])

    def retranslate_ui(self):
        self.setTitle(self.tr("Доступность навыков"))
        titles = {"mode_policy": self.tr("Режимы программы"), "agent_policy": self.tr("Навыки по типу задачи"), "unclassified_policy": self.tr("Навыки без назначения режиму")}
        labels = {
            "follow_program": self.tr("По режиму программы"), "all": self.tr("Во всех режимах"),
            "shared": self.tr("Все навыки"), "specialized": self.tr("По типу задачи"),
            "assistant_includes_code": self.tr("Для работы с программой также доступны навыки кода"),
            "general_only": self.tr("Только в общем режиме"), "all_modes": self.tr("Во всех режимах"),
        }
        for key, combo in self.combos.items():
            self.labels[key].setText(titles[key])
            combo.setAccessibleName(titles[key])
            for index in range(combo.count()):
                combo.setItemText(index, labels[combo.itemData(index)])
        self.sources_label.setText(self.tr("Источники"))
        source_labels = {"builtin": self.tr("Встроенные"), "repo": self.tr("Проект"), "user": self.tr("Пользователь"), "system": self.tr("Система"), "admin": self.tr("Администратор")}
        for key, check in self.source_checks.items():
            check.setText(source_labels[key])
            check.setAccessibleName(source_labels[key])


class SkillRuleEditor(QGroupBox):
    apply_requested = Signal(object)
    reset_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rule = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.enabled_combo = QComboBox(self)
        self.enabled_combo.setObjectName("agentSkillRuleEnabled")
        for value in (None, True, False):
            self.enabled_combo.addItem("", value)
        self.enabled_label = QLabel(self)
        self.enabled_label.setBuddy(self.enabled_combo)
        form.addRow(self.enabled_label, self.enabled_combo)
        layout.addLayout(form)
        self.mode_override = QCheckBox(self)
        self.mode_override.setObjectName("agentSkillRuleOverrideModes")
        self.agent_override = QCheckBox(self)
        self.agent_override.setObjectName("agentSkillRuleOverrideAgents")
        self.mode_checks = {}
        self.agent_checks = {}
        layout.addWidget(self.mode_override)
        modes = QGridLayout()
        for index, mode in enumerate(MODE_IDS):
            check = QCheckBox(self)
            check.setObjectName("agentSkillRuleMode_" + mode)
            self.mode_checks[mode] = check
            modes.addWidget(check, index // 2, index % 2)
        layout.addLayout(modes)
        layout.addWidget(self.agent_override)
        agents = QHBoxLayout()
        for agent in ("assistant", "code"):
            check = QCheckBox(self)
            check.setObjectName("agentSkillRuleAgent_" + agent)
            self.agent_checks[agent] = check
            agents.addWidget(check)
        agents.addStretch(1)
        layout.addLayout(agents)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.apply_button = QPushButton(self)
        self.apply_button.setObjectName("agentSkillRuleApply")
        self.reset_button = QPushButton(self)
        self.reset_button.setObjectName("agentSkillRuleReset")
        buttons.addWidget(self.apply_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.mode_override.toggled.connect(self._update_enabled)
        self.agent_override.toggled.connect(self._update_enabled)
        self.apply_button.clicked.connect(lambda: self.apply_requested.emit(self.rule()))
        self.reset_button.clicked.connect(self.reset_requested)
        self.retranslate_ui()
        self.load(None, {})

    def load(self, skill, rule):
        self._rule = dict(rule)
        self.setEnabled(bool(skill))
        self.enabled_combo.setCurrentIndex(self.enabled_combo.findData(rule.get("enabled")))
        self.mode_override.setChecked("modes" in rule)
        self.agent_override.setChecked("agents" in rule)
        for mode, check in self.mode_checks.items():
            check.setChecked(mode in rule.get("modes", (skill or {}).get("modes", [])))
        for agent, check in self.agent_checks.items():
            check.setChecked(agent in rule.get("agents", (skill or {}).get("agents", [])))
        self._update_enabled()

    def rule(self):
        result = dict(self._rule)
        for key in ("enabled", "modes", "agents"):
            result.pop(key, None)
        enabled = self.enabled_combo.currentData()
        if enabled is not None:
            result["enabled"] = enabled
        if self.mode_override.isChecked():
            result["modes"] = [key for key, check in self.mode_checks.items() if check.isChecked()]
        if self.agent_override.isChecked():
            result["agents"] = [key for key, check in self.agent_checks.items() if check.isChecked()]
        return result

    def _update_enabled(self):
        for check in self.mode_checks.values():
            check.setEnabled(self.mode_override.isChecked())
        for check in self.agent_checks.values():
            check.setEnabled(self.agent_override.isChecked())

    def retranslate_ui(self):
        self.setTitle(self.tr("Индивидуальное правило выбранного навыка"))
        self.enabled_label.setText(self.tr("Включение в Screph"))
        for index, text in enumerate((self.tr("По общим настройкам"), self.tr("Разрешить"), self.tr("Отключить"))):
            self.enabled_combo.setItemText(index, text)
        self.mode_override.setText(self.tr("Задать режимы вместо рекомендации навыка"))
        self.agent_override.setText(self.tr("Задать типы задач вместо общего правила"))
        for mode, check in self.mode_checks.items():
            check.setText(program_mode_display_name(mode))
        self.agent_checks["assistant"].setText(self.tr("Работа в основном интерфейсе"))
        self.agent_checks["code"].setText(self.tr("Работа с кодом"))
        self.apply_button.setText(self.tr("Применить правило"))
        self.reset_button.setText(self.tr("Сбросить правило"))
        self.note.setText(self.tr("Пустой список исключает навык для всех режимов или типов задач. Разрешение в Screph не отменяет отключение в профиле Codex и исключение источника."))
        self.enabled_combo.setAccessibleName(self.enabled_label.text())
        for control in (self.mode_override, self.agent_override, self.apply_button, self.reset_button, *self.mode_checks.values(), *self.agent_checks.values()):
            control.setAccessibleName(control.text())
