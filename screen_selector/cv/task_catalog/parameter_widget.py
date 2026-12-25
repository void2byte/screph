"""Small common-settings form; native steps remain the only executable state."""

from PySide6.QtCore import QEvent, QLocale, QRegularExpression, Signal
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .parameters import parameter_values


class RecipeParametersWidget(QGroupBox):
    values_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("CVRecipeParameters")
        self._parameters = ()
        self._editors = {}
        self._labels = {}
        root = QVBoxLayout(self)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        root.addLayout(self.form)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.reset_button = QPushButton(self)
        self.reset_button.setObjectName("CVRecipeResetParameters")
        self.reset_button.clicked.connect(self.reset_values)
        root.addWidget(self.reset_button)
        self.retranslate_ui()

    def set_parameters(self, parameters, values=None):
        effective = parameter_values(parameters, values)
        while self.form.rowCount():
            self.form.removeRow(0)
        self._parameters = tuple(parameters)
        self._editors = {}
        self._labels = {}
        for definition in self._parameters:
            if definition.kind == "bool":
                editor = QCheckBox(self)
                editor.toggled.connect(lambda _value: self.values_changed.emit())
            elif definition.kind == "choice":
                editor = QComboBox(self)
                for value in definition.choices:
                    editor.addItem(str(value), value)
                editor.currentIndexChanged.connect(
                    lambda _value: self.values_changed.emit()
                )
            else:
                # Preserve every authored digit, including scientific notation.
                # Spin boxes silently round floats and clamp large integers.
                editor = QLineEdit(self)
                if definition.kind == "float":
                    validator = QDoubleValidator(editor)
                    validator.setLocale(QLocale.c())
                else:
                    validator = QRegularExpressionValidator(
                        QRegularExpression(r"[+-]?\d+"), editor
                    )
                editor.setValidator(validator)
                editor.textChanged.connect(lambda _value: self.values_changed.emit())
            editor.setObjectName(f"CVRecipeParameter_{definition.key}")
            label = QLabel(self)
            label.setBuddy(editor)
            self.form.addRow(label, editor)
            self._editors[definition.key] = editor
            self._labels[definition.key] = label
        self.set_values(effective)
        self.setVisible(bool(self._parameters))
        self.retranslate_ui()

    def values(self):
        result = {}
        for definition in self._parameters:
            editor = self._editors[definition.key]
            if definition.kind == "bool":
                value = editor.isChecked()
            elif definition.kind == "choice":
                value = editor.currentData()
            else:
                try:
                    value = (
                        int(editor.text())
                        if definition.kind == "int"
                        else float(editor.text())
                    )
                except ValueError as exc:
                    raise ValueError(
                        self.tr("Введите число: {}.").format(self.tr(definition.label))
                    ) from exc
            result[definition.key] = value
        return parameter_values(self._parameters, result)

    def set_values(self, values):
        effective = parameter_values(self._parameters, values)
        for definition in self._parameters:
            editor = self._editors[definition.key]
            blocked = editor.blockSignals(True)
            value = effective[definition.key]
            if definition.kind == "bool":
                editor.setChecked(value)
            elif definition.kind == "choice":
                editor.setCurrentIndex(editor.findData(value))
            else:
                editor.setText(str(value))
            editor.blockSignals(blocked)

    def reset_values(self):
        self.set_values({})
        self.values_changed.emit()

    def retranslate_ui(self):
        self.setTitle(self.tr("Общие настройки сценария"))
        self.note.setText(
            self.tr(
                "Начальные значения требуют проверки на вашем изображении. "
                "Общие настройки меняют параметры указанных шагов; схему можно редактировать отдельно."
            )
        )
        self.reset_button.setText(self.tr("Начальные значения"))
        for definition in self._parameters:
            label = self.tr(definition.label)
            self._labels[definition.key].setText(label)
            editor = self._editors[definition.key]
            editor.setAccessibleName(label)
            details = self.tr(definition.description)
            if definition.minimum is not None or definition.maximum is not None:
                limits = self.tr("Диапазон: {minimum} … {maximum}").format(
                    minimum=(
                        definition.minimum if definition.minimum is not None else "−∞"
                    ),
                    maximum=(
                        definition.maximum if definition.maximum is not None else "∞"
                    ),
                )
                details = "\n".join(filter(None, (details, limits)))
            editor.setToolTip(details)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "note"):
            self.retranslate_ui()
