"""Author one exact Final Code Runtime scenario."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from runtime.process_host import ProcessTerminalState
from runtime.scenarios import RuntimeAssertionSpec

from ..final_code_reporting import (
    FINAL_CODE_ASSERTION_OWNER,
    FINAL_CODE_ASSERTION_VERSION,
    FINAL_CODE_DURATION_ASSERTION,
    FINAL_CODE_EXIT_CODE_ASSERTION,
    FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION,
    FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
    FINAL_CODE_TERMINAL_STATE_ASSERTION,
)


class FinalCodeScenarioDialog(QDialog):
    """Collect strict process assertions; persistence stays in the caller."""

    def __init__(
        self,
        *,
        default_scenario_id: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._static_ui_translations = []
        self.setWindowTitle(QCoreApplication.translate('FinalCodeScenarioDialog', 'Новый сценарий Final Code'))
        self._static_ui_translations.append(lambda target=self: target.setWindowTitle(QCoreApplication.translate('FinalCodeScenarioDialog', 'Новый сценарий Final Code')))
        self.setModal(True)
        self.setSizePolicy(
            QSizePolicy.Policy.MinimumExpanding,
            QSizePolicy.Policy.Minimum,
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        intro = QLabel(
            QCoreApplication.translate('FinalCodeScenarioDialog', 'Сценарий привязывается к точной ревизии конечного кода и сохраняет проверяемые ожидания в проекте.'),
            self,
        )
        self._static_ui_translations.append(lambda target=intro: target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Сценарий привязывается к точной ревизии конечного кода и сохраняет проверяемые ожидания в проекте.')))
        intro.setWordWrap(True)
        root.addWidget(intro)

        identity_group = QGroupBox(QCoreApplication.translate('FinalCodeScenarioDialog', 'Идентичность'), self)
        self._static_ui_translations.append(lambda target=identity_group: target.setTitle(QCoreApplication.translate('FinalCodeScenarioDialog', 'Идентичность')))
        identity_form = QFormLayout(identity_group)
        self.scenario_id_edit = QLineEdit(identity_group)
        self.scenario_id_edit.setObjectName("finalCodeScenarioId")
        self.scenario_id_edit.setText(str(default_scenario_id or "").strip())
        self.scenario_id_edit.setPlaceholderText("final-code:smoke:revision")
        identity_form.addRow(self.tr("Идентификатор сценария"), self.scenario_id_edit)
        self._static_ui_translations.append(
            lambda: identity_form.labelForField(self.scenario_id_edit).setText(
                self.tr("Идентификатор сценария")
            )
        )
        root.addWidget(identity_group)

        assertions_group = QGroupBox(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверки процесса'), self)
        self._static_ui_translations.append(lambda target=assertions_group: target.setTitle(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверки процесса')))
        assertions_form = QFormLayout(assertions_group)
        assertions_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )

        self.terminal_state_check = QCheckBox(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять'), assertions_group)
        self._static_ui_translations.append(lambda target=self.terminal_state_check: target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять')))
        self.terminal_state_check.setChecked(True)
        self.terminal_state_combo = QComboBox(assertions_group)
        self.terminal_state_combo.setObjectName("finalCodeTerminalState")
        for state in ProcessTerminalState:
            self.terminal_state_combo.addItem(state.value, state.value)
        terminal_row = self._checked_editor_row(
            self.terminal_state_check, self.terminal_state_combo, assertions_group,
        )
        assertions_form.addRow(self.tr("Итоговое состояние"), terminal_row)
        self._static_ui_translations.append(
            lambda: assertions_form.labelForField(terminal_row).setText(
                self.tr("Итоговое состояние")
            )
        )

        self.exit_code_check = QCheckBox(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять'), assertions_group)
        self._static_ui_translations.append(lambda target=self.exit_code_check: target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять')))
        self.exit_code_check.setChecked(True)
        self.exit_code_spin = QSpinBox(assertions_group)
        self.exit_code_spin.setObjectName("finalCodeExitCode")
        self.exit_code_spin.setRange(-2_147_483_648, 2_147_483_647)
        self.exit_code_spin.setValue(0)
        exit_code_row = self._checked_editor_row(
            self.exit_code_check, self.exit_code_spin, assertions_group,
        )
        assertions_form.addRow(self.tr("Код завершения"), exit_code_row)
        self._static_ui_translations.append(
            lambda: assertions_form.labelForField(exit_code_row).setText(
                self.tr("Код завершения")
            )
        )

        self.stdout_contains_edit = QLineEdit(assertions_group)
        self.stdout_contains_edit.setObjectName("finalCodeStdoutContains")
        self.stdout_contains_edit.setPlaceholderText(
            QCoreApplication.translate('FinalCodeScenarioDialog', 'Необязательно: текст, который должен быть в stdout')
        )
        self._static_ui_translations.append(lambda target=self.stdout_contains_edit: target.setPlaceholderText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Необязательно: текст, который должен быть в stdout')))
        assertions_form.addRow(QCoreApplication.translate('FinalCodeScenarioDialog', 'Stdout содержит'), self.stdout_contains_edit)
        self._static_ui_translations.append(lambda target=assertions_form.labelForField(self.stdout_contains_edit): target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Stdout содержит')))

        self.stderr_not_contains_edit = QLineEdit(assertions_group)
        self.stderr_not_contains_edit.setObjectName("finalCodeStderrNotContains")
        self.stderr_not_contains_edit.setPlaceholderText(
            QCoreApplication.translate('FinalCodeScenarioDialog', 'Необязательно: текст, которого не должно быть в stderr')
        )
        self._static_ui_translations.append(lambda target=self.stderr_not_contains_edit: target.setPlaceholderText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Необязательно: текст, которого не должно быть в stderr')))
        assertions_form.addRow(
            QCoreApplication.translate('FinalCodeScenarioDialog', 'Stderr не содержит'),
            self.stderr_not_contains_edit,
        )
        self._static_ui_translations.append(lambda target=assertions_form.labelForField(self.stderr_not_contains_edit): target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Stderr не содержит')))

        self.duration_check = QCheckBox(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять'), assertions_group)
        self._static_ui_translations.append(lambda target=self.duration_check: target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Проверять')))
        self.duration_spin = QSpinBox(assertions_group)
        self.duration_spin.setObjectName("finalCodeMaximumDuration")
        self.duration_spin.setRange(0, 86_400_000)
        self.duration_spin.setValue(30_000)
        self.duration_spin.setSuffix(" ms")
        assertions_form.addRow(
            QCoreApplication.translate('FinalCodeScenarioDialog', 'Максимальная длительность'),
            self._checked_editor_row(
                self.duration_check,
                self.duration_spin,
                assertions_group,
            ),
        )
        root.addWidget(assertions_group)
        self._static_ui_translations.append(lambda target=assertions_form.itemAt(assertions_form.rowCount() - 1, QFormLayout.ItemRole.LabelRole).widget(): target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Максимальная длительность')))

        self.validation_label = QLabel(self)
        self.validation_label.setObjectName("finalCodeScenarioValidation")
        self.validation_label.setWordWrap(True)
        self.validation_label.setStyleSheet("color: palette(link-visited);")
        root.addWidget(self.validation_label)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.save_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Save
        )
        self.save_button.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Создать сценарий'))
        self._static_ui_translations.append(lambda target=self.save_button: target.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Создать сценарий')))
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        root.addWidget(self.button_box)

        for signal in (
            self.scenario_id_edit.textChanged,
            self.terminal_state_check.toggled,
            self.exit_code_check.toggled,
            self.stdout_contains_edit.textChanged,
            self.stderr_not_contains_edit.textChanged,
            self.duration_check.toggled,
        ):
            signal.connect(self._update_acceptance)
        self._update_acceptance()
        self.adjustSize()
        self.setMinimumWidth(max(560, self.sizeHint().width()))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, '_static_ui_translations'):
            for translate_static in self._static_ui_translations:
                translate_static()
            self._update_acceptance()

    @staticmethod
    def _checked_editor_row(
        checkbox: QCheckBox,
        editor: QWidget,
        parent: QWidget,
    ) -> QWidget:
        container = QWidget(parent)
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(checkbox)
        row.addWidget(editor, 1)
        return container

    def scenario_id(self) -> str:
        value = self.scenario_id_edit.text().strip()
        if not value:
            raise ValueError(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Scenario ID не может быть пустым.",
            ))
        return value

    def assertions(self) -> tuple[RuntimeAssertionSpec, ...]:
        assertions: list[RuntimeAssertionSpec] = []
        if self.terminal_state_check.isChecked():
            assertions.append(
                self._assertion(
                    "terminal.state",
                    FINAL_CODE_TERMINAL_STATE_ASSERTION,
                    {"state": self.terminal_state_combo.currentData()},
                )
            )
        if self.exit_code_check.isChecked():
            assertions.append(
                self._assertion(
                    "exit.code",
                    FINAL_CODE_EXIT_CODE_ASSERTION,
                    {"equals": self.exit_code_spin.value()},
                )
            )
        stdout_text = self.stdout_contains_edit.text().strip()
        if stdout_text:
            assertions.append(
                self._assertion(
                    "stdout.contains",
                    FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
                    {"text": stdout_text},
                )
            )
        stderr_text = self.stderr_not_contains_edit.text().strip()
        if stderr_text:
            assertions.append(
                self._assertion(
                    "stderr.not_contains",
                    FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION,
                    {"text": stderr_text},
                )
            )
        if self.duration_check.isChecked():
            assertions.append(
                self._assertion(
                    "duration.maximum",
                    FINAL_CODE_DURATION_ASSERTION,
                    {"max": self.duration_spin.value()},
                )
            )
        if not assertions:
            raise ValueError(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Выберите хотя бы одну проверку.",
            ))
        return tuple(assertions)

    @staticmethod
    def _assertion(
        assertion_id: str,
        assertion_type: str,
        expected: dict[str, object],
    ) -> RuntimeAssertionSpec:
        return RuntimeAssertionSpec(
            assertion_id=assertion_id,
            owner_id=FINAL_CODE_ASSERTION_OWNER,
            assertion_type=assertion_type,
            version=FINAL_CODE_ASSERTION_VERSION,
            expected=expected,
        )

    def _update_acceptance(self, *_args) -> None:
        has_assertion = any(
            (
                self.terminal_state_check.isChecked(),
                self.exit_code_check.isChecked(),
                bool(self.stdout_contains_edit.text().strip()),
                bool(self.stderr_not_contains_edit.text().strip()),
                self.duration_check.isChecked(),
            )
        )
        has_id = bool(self.scenario_id_edit.text().strip())
        self.save_button.setEnabled(has_id and has_assertion)
        if not has_id:
            self.validation_label.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Укажите стабильный Scenario ID.'))
        elif not has_assertion:
            self.validation_label.setText(QCoreApplication.translate('FinalCodeScenarioDialog', 'Выберите хотя бы одну проверку.'))
        else:
            self.validation_label.clear()

    def accept(self) -> None:
        try:
            self.scenario_id()
            self.assertions()
        except ValueError as exc:
            self.validation_label.setText(str(exc))
            return
        super().accept()


__all__ = ["FinalCodeScenarioDialog"]
