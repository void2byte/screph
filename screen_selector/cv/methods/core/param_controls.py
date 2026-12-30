"""One editing control per method parameter, for every view of the same settings."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QWidget

from screen_selector.shared.widgets.json_param_editor import JsonParamEditor
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl

from .param_normalization import coerce_multi_choice_value
from .schema import ParamDef

Commit = Callable[[str, Any], None]


def create_param_control(
    p: ParamDef,
    value: Any,
    parent: QWidget,
    *,
    commit: Commit,
    preview: Commit | None = None,
    method_key: str = "",
) -> QWidget:
    """Build the control of ``p``; ``commit`` gets finished edits, ``preview`` scrubbing."""
    if p.kind == "json":
        w = JsonParamEditor(value, parent)
        w.valueCommitted.connect(lambda new: commit(p.name, new))
        return w
    if p.kind in {"int", "float"}:
        w = NumericParamControl(p, value, parent)
        if preview is not None:
            w.previewValueChanged.connect(lambda new: preview(p.name, new))
        w.valueCommitted.connect(lambda _old, new: commit(p.name, new))
        return w
    if p.kind == "bool":
        w = QCheckBox(parent)
        w.setChecked(bool(value))
        w.toggled.connect(lambda checked: commit(p.name, bool(checked)))
        return w
    if p.kind == "choice":
        w = QComboBox(parent)
        for c in p.choices or ():
            w.addItem(str(c.label), c.value)
        _select_choice(w, value)
        w.currentIndexChanged.connect(lambda _index: commit(p.name, w.currentData()))
        return w
    if p.kind == "multi_choice":
        return _multi_choice_control(p, value, parent, commit)
    if p.kind == "str":
        w = QLineEdit(parent)
        w.setText(str(value or ""))
        if method_key == "Depth" and p.name in {"model_path", "depth_path"}:
            from ...panel.depth_result import add_depth_path_picker
            add_depth_path_picker(w, p.name)
        w.editingFinished.connect(lambda: commit(p.name, w.text()))
        return w
    return QLabel(QCoreApplication.translate("MethodParamsEditor", "Неподдерживаемый тип"), parent)


def show_param_value(control: QWidget, p: ParamDef, value: Any) -> bool:
    """Show a value changed elsewhere without reporting it as an edit here.

    False means the control cannot be updated in place and must be rebuilt.
    """
    if isinstance(control, NumericParamControl):
        if control.value() != value:
            control.set_value(value)
        return True
    if isinstance(control, QCheckBox):
        with QSignalBlocker(control):
            control.setChecked(bool(value))
        return True
    if isinstance(control, QComboBox):
        with QSignalBlocker(control):
            _select_choice(control, value)
        return True
    if isinstance(control, QLineEdit):
        if control.text() != str(value or ""):
            control.setText(str(value or ""))
        return True
    return False


def _select_choice(combo: QComboBox, value: Any) -> None:
    index = combo.findData(value)
    if index < 0:
        index = combo.findText(str(value))
    if index >= 0:
        combo.setCurrentIndex(index)


def _multi_choice_control(p: ParamDef, value: Any, parent: QWidget, commit: Commit) -> QWidget:
    container = QWidget(parent)
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    current_values = {
        str(item or "").strip().lower() for item in coerce_multi_choice_value(p, value)
    }
    checkboxes: list[tuple[str, QCheckBox]] = []
    for c in p.choices or ():
        choice_value = str(getattr(c, "value", "") or "").strip().lower()
        cb = QCheckBox(str(c.label), container)
        cb.setObjectName(f"cvParam_{p.name}_{choice_value}")
        cb.setAccessibleName(f"{p.label}: {c.label}")
        cb.setAccessibleDescription(p.help)
        cb.setChecked(choice_value in current_values)
        checkboxes.append((choice_value, cb))
        row.addWidget(cb)
    row.addStretch(1)
    if checkboxes:
        container.setFocusProxy(checkboxes[0][1])

    def _toggled(_checked: bool) -> None:
        selected = [key for key, checkbox in checkboxes if checkbox.isChecked()]
        if not selected:
            # At least one output stays selected.
            key, checkbox = checkboxes[0]
            with QSignalBlocker(checkbox):
                checkbox.setChecked(True)
            selected = [key]
        commit(p.name, selected)

    for _key, checkbox in checkboxes:
        checkbox.toggled.connect(_toggled)
    return container


__all__ = ["create_param_control", "show_param_value"]
