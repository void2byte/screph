from __future__ import annotations

import json
from typing import Dict, Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..registry import get_step_definitions_from_registry, get_step_title, merge_params_with_defaults
from .models import GraphNodeSpec


class AdvancedMethodNodeSettingsDialog(QDialog):
    def __init__(self, node: GraphNodeSpec, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._node = node
        self._param_widgets: Dict[str, QWidget] = {}
        self._generic_params_edit: QPlainTextEdit | None = None
        self._const_bool_checkbox: QCheckBox | None = None

        self.setWindowTitle(self.tr("Поток методов · {title}").format(
            title=str(node.title or node.node_type or self.tr("Узел"))
        ))
        self.setModal(True)
        self.resize(520, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        form_host = QWidget(self)
        self._form = QFormLayout(form_host)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(8)
        root.addWidget(form_host, 1)

        self._title_edit = QLineEdit(str(node.title or node.node_type or ""), self)
        self._enabled_check = QCheckBox(self.tr("Включено"), self)
        self._enabled_check.setChecked(bool(getattr(node, "enabled", True)))

        self._form.addRow(QLabel(self.tr("Тип"), self), QLabel(str(node.node_type or ""), self))
        self._form.addRow(QLabel(self.tr("Роль"), self), QLabel(str(getattr(node.role, "value", node.role) or ""), self))
        self._form.addRow(QLabel(self.tr("Отображаемое название"), self), self._title_edit)
        self._form.addRow(QLabel(self.tr("Состояние"), self), self._enabled_check)

        self._build_param_editor()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _build_param_editor(self) -> None:
        node_type = str(self._node.node_type or "")
        merged = merge_params_with_defaults(node_type, dict(self._node.params or {}))

        if node_type == "const_bool":
            checkbox = QCheckBox(self.tr("Истина"), self)
            checkbox.setChecked(bool(merged.get("value", False)))
            self._const_bool_checkbox = checkbox
            self._form.addRow(QLabel(self.tr("Значение"), self), checkbox)
            return

        defs = get_step_definitions_from_registry()
        definition = defs.get(node_type)
        if definition is not None and getattr(definition, "params", None):
            for param in definition.params:
                widget: QWidget
                current_value = merged.get(param.name, param.default)
                if param.kind == "int":
                    spin = QSpinBox(self)
                    if param.min_value is not None:
                        spin.setMinimum(int(param.min_value))
                    if param.max_value is not None:
                        spin.setMaximum(int(param.max_value))
                    spin.setSingleStep(int(param.step or 1))
                    spin.setValue(int(current_value or 0))
                    widget = spin
                elif param.kind == "float":
                    spin = QDoubleSpinBox(self)
                    if param.min_value is not None:
                        spin.setMinimum(float(param.min_value))
                    if param.max_value is not None:
                        spin.setMaximum(float(param.max_value))
                    spin.setSingleStep(float(param.step or 0.1))
                    spin.setDecimals(3)
                    spin.setValue(float(current_value or 0.0))
                    widget = spin
                elif param.kind == "bool":
                    check = QCheckBox(self)
                    check.setChecked(bool(current_value))
                    widget = check
                elif param.kind == "choice":
                    combo = QComboBox(self)
                    for choice in param.choices or ():
                        combo.addItem(str(choice.label), choice.value)
                    index = combo.findData(current_value)
                    if index < 0:
                        index = combo.findText(str(current_value))
                    if index >= 0:
                        combo.setCurrentIndex(index)
                    widget = combo
                else:
                    edit = QLineEdit(str(current_value or ""), self)
                    widget = edit
                self._param_widgets[param.name] = widget
                self._form.addRow(QLabel(str(param.label or param.name), self), widget)
            return

        label = QLabel(
            self.tr("Для этого блока не зарегистрирована типизированная схема параметров. "
                    "Вы всё ещё можете редактировать raw-параметры как JSON."),
            self,
        )
        label.setWordWrap(True)
        self._form.addRow(QLabel(self.tr("Параметры"), self), label)

        json_edit = QPlainTextEdit(self)
        json_edit.setPlaceholderText(self.tr("Введите JSON"))
        json_edit.setPlainText(json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True))
        json_edit.setMinimumHeight(180)
        self._generic_params_edit = json_edit
        self._form.addRow(QLabel(self.tr("JSON параметров"), self), json_edit)

    def _collect_params(self) -> dict:
        if self._const_bool_checkbox is not None:
            return {"value": bool(self._const_bool_checkbox.isChecked())}

        if self._param_widgets:
            collected: dict = {}
            for name, widget in self._param_widgets.items():
                if isinstance(widget, QSpinBox):
                    collected[name] = int(widget.value())
                elif isinstance(widget, QDoubleSpinBox):
                    collected[name] = float(widget.value())
                elif isinstance(widget, QCheckBox):
                    collected[name] = bool(widget.isChecked())
                elif isinstance(widget, QComboBox):
                    collected[name] = widget.currentData()
                elif isinstance(widget, QLineEdit):
                    collected[name] = widget.text()
            return collected

        if self._generic_params_edit is not None:
            raw = str(self._generic_params_edit.toPlainText() or "").strip()
            if not raw:
                return {}
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Params JSON must contain an object.")
            return dict(parsed)

        return dict(self._node.params or {})

    def get_result(self) -> tuple[str, bool, dict]:
        params = self._collect_params()
        title = str(self._title_edit.text() or "").strip() or str(
            self._node.title or get_step_title(str(self._node.node_type or "")) or self._node.node_type or "Node"
        )
        enabled = bool(self._enabled_check.isChecked())
        return title, enabled, params

    def accept(self) -> None:
        try:
            self.get_result()
        except Exception as exc:
            QMessageBox.warning(self, self.tr("Некорректные настройки"), str(exc))
            return
        super().accept()
