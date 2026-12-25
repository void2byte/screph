"""Typed editors for plan options and per-scenario parameters."""

from PySide6.QtCore import QT_TRANSLATE_NOOP

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QSpinBox, QVBoxLayout, QWidget,
)

from ..catalog import scenario_catalog
from ..plans import RunPlan
from .model_panel import ModelLimitsEditor


class PlanOptionsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parameters = {}
        self.current_id = ""
        self.editors = {}
        self.definitions = {item.scenario_id: item for item in scenario_catalog()}
        layout = QVBoxLayout(self)
        self.plan_group = QGroupBox(self.tr("Настройки набора"), self)
        form = QFormLayout(self.plan_group)
        self.repetitions = QSpinBox(self)
        self.repetitions.setObjectName("applicationTestLabRepetitions")
        self.repetitions.setRange(1, 20)
        self.timeout_multiplier = QSpinBox(self)
        self.timeout_multiplier.setObjectName("applicationTestLabTimeoutMultiplier")
        self.timeout_multiplier.setRange(1, 10)
        self.timeout_multiplier.setValue(3)
        self.stop_on_failure = QCheckBox(self.tr("Остановиться при первой ошибке"), self)
        self.stop_on_failure.setObjectName("applicationTestLabStopOnFailure")
        form.addRow(self.tr("Повторений набора"), self.repetitions)
        form.addRow(self.tr("Запас времени × оценка"), self.timeout_multiplier)
        form.addRow(self.stop_on_failure)
        layout.addWidget(self.plan_group)
        self.model_limits = ModelLimitsEditor(self)
        layout.addWidget(self.model_limits)
        self.scenario_group = QGroupBox(self.tr("Настройки выбранного теста"), self)
        self.form = QFormLayout(self.scenario_group)
        layout.addWidget(self.scenario_group)
        layout.addStretch()

    def retranslate_ui(self):
        self.plan_group.setTitle(self.tr("Настройки набора"))
        self.plan_group.layout().labelForField(self.repetitions).setText(self.tr("Повторений набора"))
        self.plan_group.layout().labelForField(self.timeout_multiplier).setText(self.tr("Запас времени × оценка"))
        self.stop_on_failure.setText(self.tr("Остановиться при первой ошибке"))
        self.scenario_group.setTitle(self.tr("Настройки выбранного теста"))
        self.show_scenario(self.current_id)
        self.model_limits.retranslate_ui()

    def show_scenario(self, scenario_id: str) -> None:
        self._store_current()
        self.current_id = scenario_id
        self.editors.clear()
        while self.form.rowCount():
            self.form.removeRow(0)
        definition = self.definitions.get(scenario_id)
        if definition is None:
            return
        fields = definition.parameters
        if not fields:
            self.form.addRow(QLabel(self.tr("У этого теста нет дополнительных настроек."), self))
        for field in fields:
            value = self.parameters.get(scenario_id, {}).get(field.name, field.default)
            if field.kind == "int":
                editor = QSpinBox(self)
                editor.setRange(field.minimum, field.maximum)
                editor.setValue(value)
            elif field.kind == "bool":
                editor = QCheckBox(self)
                editor.setChecked(value)
            elif field.kind == "text":
                editor = QLineEdit(str(value), self)
                editor.setMaxLength(field.maximum)
            elif field.kind == "choice":
                editor = QComboBox(self)
                for choice in field.choices:
                    label = {"all": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Все типы"), "ordinary": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Обычные области"), "dataset": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Области датасетов"), "feature": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Признаки"),
                             "disabled": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Не перемещать курсор"),
                             "selected": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Настроенный ввод Screph"),
                             "windows_diagnostic": QT_TRANSLATE_NOOP("PlanOptionsPanel", "Windows SendInput — только диагностика")}.get(choice, choice)
                    editor.addItem(QCoreApplication.translate("PlanOptionsPanel", label), choice)
                editor.setCurrentIndex(editor.findData(value))
            else:
                raise ValueError(f"Unsupported parameter editor: {field.kind}")
            editor.setObjectName(f"testParameter_{field.name}")
            self.editors[field.name] = editor
            self.form.addRow(QCoreApplication.translate("ApplicationTestLabCatalog", field.title), editor)

    def _store_current(self) -> None:
        if not self.current_id:
            return
        values = {}
        for key, editor in self.editors.items():
            if isinstance(editor, QCheckBox):
                values[key] = editor.isChecked()
            elif isinstance(editor, QSpinBox):
                values[key] = editor.value()
            elif isinstance(editor, QLineEdit):
                values[key] = editor.text()
            else:
                values[key] = editor.currentData()
        self.parameters[self.current_id] = values

    def plan(self, scenario_ids) -> RunPlan:
        self._store_current()
        return RunPlan(tuple(scenario_ids), {key: self.parameters.get(key, {}) for key in scenario_ids},
                       self.repetitions.value(), self.timeout_multiplier.value(), self.stop_on_failure.isChecked(),
                       self.model_limits.limits()).validated()

    def load_plan(self, plan: RunPlan) -> None:
        self.current_id = ""
        self.parameters = {key: dict(value) for key, value in plan.parameters.items()}
        self.repetitions.setValue(plan.repetitions)
        self.timeout_multiplier.setValue(plan.timeout_multiplier)
        self.stop_on_failure.setChecked(plan.stop_on_failure)
        self.model_limits.load(plan.model_limits)
