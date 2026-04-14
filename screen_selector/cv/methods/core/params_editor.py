from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QDoubleSpinBox,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QVBoxLayout,
)

from .param_normalization import (
    _SKIP,
    coerce_multi_choice_value as _coerce_multi_choice_value,
    coerce_param_value as _coerce_param_value,
    normalize_external_params_for_mode,
    normalize_params_against_schema,
)
from .params_store import load_method_params, save_method_params
from .registry import get_method
from .schema import ParamDef


class MethodParamsEditor(QWidget):
    params_changed = Signal(str, dict)

    def __init__(self, panel, parent: Optional[QWidget] = None):
        super().__init__(parent or panel)
        self._panel = panel
        self._mode: str = ""
        self._schema: Tuple[ParamDef, ...] = ()
        self._defaults: Dict[str, Any] = {}
        self._params: Dict[str, Any] = {}
        self._widgets: Dict[str, QWidget] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self._form_container = QWidget(self)
        self._form = QFormLayout(self._form_container)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setSpacing(4)
        root.addWidget(self._form_container)

    def get_mode(self) -> str:
        return self._mode

    def get_params(self) -> Dict[str, Any]:
        return dict(self._params or {})

    def has_param(self, name: str) -> bool:
        target = str(name or "").strip()
        return any(
            str(getattr(param, "name", "") or "").strip() == target
            for param in tuple(self._schema or ())
        )

    def set_mode(self, mode: str) -> None:
        mode_key = str(mode or "").strip()
        if mode_key == self._mode:
            return
        self._mode = mode_key
        self._load_schema_and_params()
        self._render()
        self._emit_params_changed()

    def reset_to_defaults(self) -> None:
        if not self._mode:
            return
        self._params = self._normalize_params_against_schema(
            dict(self._defaults or {}),
            include_defaults=True,
        )
        save_method_params(self._panel, self._mode, self._params)
        self._render()
        self._emit_params_changed()
        self._mark_dirty()

    def update_params(self, updates: Dict[str, Any]) -> None:
        if not self._mode:
            return
        merged = dict(self._params or {})
        merged.update(self._normalize_external_params(updates))
        self._params = self._normalize_params_against_schema(
            merged,
            include_defaults=True,
        )
        save_method_params(self._panel, self._mode, self._params)
        self._render()
        self._emit_params_changed()
        self._mark_dirty()

    def apply_external_params(self, params: Dict[str, Any]) -> None:
        self.update_params(self._normalize_external_params(params))

    def set_multi_choice_choice_state(
        self,
        name: str,
        choice_value: Any,
        checked: bool,
    ) -> bool:
        if not self._mode:
            return False
        key = str(name or "").strip()
        target_value = str(choice_value or "").strip().lower()
        if not key or not target_value:
            return False

        param = next(
            (
                item
                for item in tuple(self._schema or ())
                if str(getattr(item, "name", "") or "").strip() == key
            ),
            None,
        )
        if param is None or str(getattr(param, "kind", "") or "").strip() != "multi_choice":
            return False

        current_values = _coerce_multi_choice_value(
            param,
            self._params.get(key, getattr(param, "default", None)),
        )
        normalized_current = [
            str(item or "").strip().lower()
            for item in current_values
            if str(item or "").strip()
        ]
        if checked:
            if target_value in normalized_current:
                return False
            updated = list(normalized_current) + [target_value]
        else:
            updated = [item for item in normalized_current if item != target_value]
            if not updated:
                return False

        self._params[key] = _coerce_multi_choice_value(param, updated)
        save_method_params(self._panel, self._mode, self._params)
        self._render()
        self._emit_params_changed()
        self._mark_dirty()
        return True

    def _load_schema_and_params(self) -> None:
        method = get_method(self._mode) if self._mode else None
        if method is None:
            self._schema = ()
            self._defaults = {}
            self._params = {}
            self._emit_params_changed()
            return
        schema = tuple(method.get_params_schema(self._panel) or ())
        defaults = dict(method.get_default_params(self._panel) or {})
        stored = load_method_params(self._panel, self._mode)
        self._schema = schema
        self._defaults = defaults
        merged = dict(defaults)
        merged.update(self._normalize_external_params(stored))
        self._params = self._normalize_params_against_schema(
            merged,
            include_defaults=True,
        )
        save_method_params(self._panel, self._mode, self._params)

    def _normalize_external_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return normalize_external_params_for_mode(
            self._mode,
            params,
            schema=self._schema,
        )

    def _normalize_params_against_schema(
        self,
        params: Dict[str, Any],
        *,
        include_defaults: bool = False,
    ) -> Dict[str, Any]:
        return normalize_params_against_schema(
            self._schema,
            params,
            defaults=self._defaults,
            include_defaults=include_defaults,
        )

    def _clear_form(self) -> None:
        self._widgets.clear()
        while self._form.rowCount() > 0:
            self._form.removeRow(0)

    def _render(self) -> None:
        self._clear_form()
        if not self._mode:
            self._form.addRow(QLabel(self.tr("Режим не выбран"), self))
            return
        if not self._schema:
            self._form.addRow(QLabel(self.tr("Нет параметров"), self))
            return
        for p in self._schema:
            w = self._create_widget_for_param(p)
            self._widgets[p.name] = w
            self._form.addRow(QLabel(p.label, self), w)

    def _create_widget_for_param(self, p: ParamDef) -> QWidget:
        if p.kind == "int":
            w = QSpinBox(self)
            if p.min_value is not None:
                w.setMinimum(int(p.min_value))
            if p.max_value is not None:
                w.setMaximum(int(p.max_value))
            w.setSingleStep(int(p.step or 1))
            w.setValue(int(self._params.get(p.name, p.default) or 0))
            w.valueChanged.connect(lambda v, name=p.name: self._on_param_changed(name, int(v)))
            return w
        if p.kind == "float":
            w = QDoubleSpinBox(self)
            if p.min_value is not None:
                w.setMinimum(float(p.min_value))
            if p.max_value is not None:
                w.setMaximum(float(p.max_value))
            w.setSingleStep(float(p.step or 0.1))
            w.setDecimals(3)
            w.setValue(float(self._params.get(p.name, p.default) or 0.0))
            w.valueChanged.connect(lambda v, name=p.name: self._on_param_changed(name, float(v)))
            return w
        if p.kind == "bool":
            w = QCheckBox(self)
            w.setChecked(bool(self._params.get(p.name, p.default)))
            w.toggled.connect(lambda v, name=p.name: self._on_param_changed(name, bool(v)))
            return w
        if p.kind == "choice":
            w = QComboBox(self)
            for c in p.choices or ():
                w.addItem(str(c.label), c.value)
            current_val = self._params.get(p.name, p.default)
            idx = w.findData(current_val)
            if idx < 0:
                idx = w.findText(str(current_val))
            if idx >= 0:
                w.setCurrentIndex(idx)
            w.currentIndexChanged.connect(
                lambda _, name=p.name, cb=w: self._on_param_changed(name, cb.currentData())
            )
            return w
        if p.kind == "multi_choice":
            container = QWidget(self)
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            current_values = {
                str(item or "").strip().lower()
                for item in _coerce_multi_choice_value(
                    p,
                    self._params.get(p.name, p.default),
                )
            }
            checkboxes: list[tuple[str, QCheckBox]] = []
            for c in p.choices or ():
                choice_value = str(getattr(c, "value", "") or "").strip().lower()
                cb = QCheckBox(str(c.label), container)
                cb.setChecked(choice_value in current_values)
                checkboxes.append((choice_value, cb))
                row.addWidget(cb)
            row.addStretch(1)

            def _emit_multi_choice(name=p.name, items=checkboxes):
                selected = [
                    value
                    for value, checkbox in items
                    if checkbox.isChecked()
                ]
                if not selected and items:
                    value, checkbox = items[0]
                    checkbox.blockSignals(True)
                    checkbox.setChecked(True)
                    checkbox.blockSignals(False)
                    selected = [value]
                self._on_param_changed(name, list(selected))

            for _value, checkbox in checkboxes:
                checkbox.toggled.connect(
                    lambda _checked, emit=_emit_multi_choice: emit()
                )
            return container
        if p.kind == "str":
            w = QLineEdit(self)
            w.setText(str(self._params.get(p.name, p.default) or ""))
            w.editingFinished.connect(lambda name=p.name, le=w: self._on_param_changed(name, le.text()))
            return w
        return QLabel(self.tr("Неподдерживаемый тип"), self)

    def _on_param_changed(self, name: str, value: Any) -> None:
        if not self._mode:
            return
        param = next(
            (
                item
                for item in tuple(self._schema or ())
                if str(getattr(item, "name", "") or "").strip() == str(name or "").strip()
            ),
            None,
        )
        if param is not None:
            coerced = _coerce_param_value(param, value)
            if coerced is not _SKIP:
                self._params[name] = coerced
        else:
            self._params[name] = value
        save_method_params(self._panel, self._mode, self._params)
        self._emit_params_changed()
        self._mark_dirty()

    def _emit_params_changed(self) -> None:
        if not self._mode:
            return
        try:
            self.params_changed.emit(self._mode, dict(self._params or {}))
        except Exception:
            pass

    def _mark_dirty(self) -> None:
        try:
            self._panel._mark_params_dirty()
        except Exception:
            try:
                setattr(self._panel, "_params_dirty", True)
            except Exception:
                pass
