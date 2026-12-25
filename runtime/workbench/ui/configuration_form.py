"""Small schema-driven form for exact first-party target configuration."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from runtime.workbench.contracts import RunInspectionTargetDescriptor


class RuntimeConfigurationForm(QWidget):
    """Render only explicitly supported JSON-schema fields.

    Unsupported field types fail at form construction instead of being silently
    represented as strings.
    """

    configuration_changed = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._form = QFormLayout(self)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(8)
        self._editors: dict[str, QWidget] = {}
        self._schema: Mapping[str, Any] = {}
        self._updating = False
        self.setMinimumWidth(260)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Minimum,
        )

    def set_descriptor(
        self,
        descriptor: RunInspectionTargetDescriptor,
        values: Mapping[str, Any] | None = None,
    ) -> None:
        self._clear()
        self._schema = descriptor.configuration_schema
        properties = self._schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ValueError("configuration schema properties must be a mapping")
        self._updating = True
        try:
            for field_name, field_schema in properties.items():
                if not isinstance(field_name, str) or not isinstance(
                    field_schema, Mapping
                ):
                    raise ValueError("configuration schema field is malformed")
                editor = self._create_editor(field_name, field_schema)
                if bool(field_schema.get("readOnly", False)):
                    editor.setEnabled(False)
                self._editors[field_name] = editor
                self._form.addRow(str(field_schema.get("title") or field_name), editor)
            self.set_values(values or {})
        finally:
            self._updating = False

    def set_values(self, values: Mapping[str, Any]) -> None:
        previous = self._updating
        self._updating = True
        try:
            for field_name, editor in self._editors.items():
                field_schema = self._schema.get("properties", {}).get(
                    field_name,
                    {},
                )
                value = values.get(field_name, field_schema.get("default"))
                if isinstance(editor, QLineEdit):
                    editor.setText("" if value is None else str(value))
                elif isinstance(editor, QCheckBox):
                    editor.setChecked(bool(value))
                elif isinstance(editor, QComboBox):
                    index = editor.findData(value)
                    if index < 0 and value is not None:
                        raise ValueError(
                            f"unknown configured value for {field_name}: {value!r}"
                    )
                    editor.setCurrentIndex(max(0, index))
                elif isinstance(editor, QDoubleSpinBox):
                    editor.setValue(float(value if value is not None else 0.0))
                elif isinstance(editor, QSpinBox):
                    editor.setValue(int(value if value is not None else 0))
                else:
                    line = self._path_line(editor)
                    if line is None:
                        raise TypeError(f"unsupported editor for {field_name}")
                    line.setText("" if value is None else str(value))
        finally:
            self._updating = previous

    def values(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for field_name, editor in self._editors.items():
            if isinstance(editor, QLineEdit):
                result[field_name] = editor.text().strip()
            elif isinstance(editor, QCheckBox):
                result[field_name] = editor.isChecked()
            elif isinstance(editor, QComboBox):
                result[field_name] = editor.currentData()
            elif isinstance(editor, QDoubleSpinBox):
                result[field_name] = editor.value()
            elif isinstance(editor, QSpinBox):
                result[field_name] = editor.value()
            else:
                line = self._path_line(editor)
                if line is None:
                    raise TypeError(f"unsupported editor for {field_name}")
                result[field_name] = line.text().strip()
        return result

    def _create_editor(
        self,
        field_name: str,
        field_schema: Mapping[str, Any],
    ) -> QWidget:
        enum_values = field_schema.get("enum")
        if isinstance(enum_values, (tuple, list)):
            combo = QComboBox(self)
            labels = field_schema.get("x-enum-labels", enum_values)
            if not isinstance(labels, (tuple, list)) or len(labels) != len(
                enum_values
            ):
                raise ValueError(
                    f"enum labels do not match values for {field_name}"
                )
            for value, label in zip(enum_values, labels, strict=True):
                combo.addItem(str(label), value)
            combo.currentIndexChanged.connect(self._emit_change)
            return combo
        field_type = str(field_schema.get("type") or "").strip()
        if field_type == "boolean":
            checkbox = QCheckBox(self)
            checkbox.toggled.connect(self._emit_change)
            return checkbox
        if field_type == "number":
            spin = QDoubleSpinBox(self)
            spin.setDecimals(4)
            spin.setRange(
                float(field_schema.get("minimum", -1_000_000.0)),
                float(field_schema.get("maximum", 1_000_000.0)),
            )
            spin.setSingleStep(float(field_schema.get("multipleOf", 0.01)))
            spin.valueChanged.connect(self._emit_change)
            return spin
        if field_type == "integer":
            spin = QSpinBox(self)
            spin.setRange(
                int(field_schema.get("minimum", -1_000_000)),
                int(field_schema.get("maximum", 1_000_000)),
            )
            spin.setSingleStep(int(field_schema.get("multipleOf", 1)))
            spin.valueChanged.connect(self._emit_change)
            return spin
        if field_type != "string":
            raise ValueError(
                f"unsupported configuration field type for {field_name}: {field_type}"
            )
        if field_schema.get("format") == "python-file":
            container = QWidget(self)
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            line = QLineEdit(container)
            line.setObjectName("runtimeFilePathEditor")
            line.setPlaceholderText("C:\\path\\to\\main.py")
            line.textChanged.connect(self._emit_change)
            browse = QPushButton("…", container)
            browse.setObjectName('runtimePythonFileBrowse')
            browse.setToolTip(QCoreApplication.translate('RuntimeConfigurationForm', 'Выбрать Python-файл'))
            browse.setFixedWidth(browse.sizeHint().height())
            browse.clicked.connect(lambda: self._choose_python_file(line))
            row.addWidget(line, 1)
            row.addWidget(browse)
            return container
        if field_schema.get("format") == "directory":
            container = QWidget(self)
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            line = QLineEdit(container)
            line.setObjectName("runtimeDirectoryPathEditor")
            line.setPlaceholderText("C:\\path\\to\\artifacts")
            line.textChanged.connect(self._emit_change)
            browse = QPushButton("…", container)
            browse.setObjectName('runtimeDirectoryBrowse')
            browse.setToolTip(QCoreApplication.translate('RuntimeConfigurationForm', 'Выбрать каталог'))
            browse.setFixedWidth(browse.sizeHint().height())
            browse.clicked.connect(lambda: self._choose_directory(line))
            row.addWidget(line, 1)
            row.addWidget(browse)
            return container
        line = QLineEdit(self)
        line.textChanged.connect(self._emit_change)
        return line

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            for button in self.findChildren(QPushButton, 'runtimePythonFileBrowse'):
                button.setToolTip(QCoreApplication.translate('RuntimeConfigurationForm', 'Выбрать Python-файл'))
            for button in self.findChildren(QPushButton, 'runtimeDirectoryBrowse'):
                button.setToolTip(QCoreApplication.translate('RuntimeConfigurationForm', 'Выбрать каталог'))

    def _choose_python_file(self, line: QLineEdit) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate('RuntimeConfigurationForm', 'Выберите Python-файл'),
            line.text().strip(),
            "Python files (*.py)",
        )
        if selected:
            line.setText(selected)

    def _choose_directory(self, line: QLineEdit) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            QCoreApplication.translate('RuntimeConfigurationForm', 'Выберите каталог артефактов'),
            line.text().strip(),
        )
        if selected:
            line.setText(selected)

    @staticmethod
    def _path_line(editor: QWidget) -> QLineEdit | None:
        return editor.findChild(QLineEdit, "runtimeFilePathEditor") or (
            editor.findChild(QLineEdit, "runtimeDirectoryPathEditor")
        )

    def _emit_change(self, *_args) -> None:
        if not self._updating:
            self.configuration_changed.emit(self.values())

    def _clear(self) -> None:
        while self._form.rowCount():
            self._form.removeRow(0)
        self._editors.clear()
        self._schema = {}


__all__ = ["RuntimeConfigurationForm"]
