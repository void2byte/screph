"""Settings UI state projection; no settings writes or arbitrary widget lookup."""

from copy import deepcopy
from dataclasses import replace
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget
from settings_core.stores import get_nested

from .agent_settings import AgentSettingError


class ViewModelBinding:
    def __init__(
        self, page, fields, *, read_model=None, apply_model=None, controls=None
    ):
        self.page, self.fields = page, fields
        self.read_model = read_model or page._current_view_model
        self.apply_model = apply_model or page._apply_view_model
        self.controls = controls or {}
        self.baseline = deepcopy(self.values())

    def values(self):
        model = self.read_model()
        return {
            key: deepcopy(
                getattr(model, field[0]).get(
                    field[1], True if field[0] == "competencies" else ""
                )
                if isinstance(field, tuple)
                else getattr(model, field)
            )
            for key, field in self.fields.items()
        }

    def validate_projection(self, patch):
        for key, value in patch.items():
            target = self.target(key)
            if target is not None:
                validate_control(target, value)

    def sync(self, patch):
        current = self.read_model()
        updates = {}
        for key, value in patch.items():
            field = self.fields.get(key)
            if field is None:
                continue
            if isinstance(field, tuple):
                values = updates.setdefault(
                    field[0], deepcopy(getattr(current, field[0]) or {})
                )
                values[field[1]] = deepcopy(value)
            else:
                updates[field] = deepcopy(value)
        if not updates:
            return
        model = replace(self.read_model(), **updates)
        # Preserve the current model's unrelated draft fields and block the page's
        # normal full-payload persistence signals during this projection.
        blockers = [
            QSignalBlocker(widget)
            for widget in [self.page, *self.page.findChildren(QWidget)]
        ]
        try:
            self.apply_model(model)
        finally:
            del blockers
        for key in patch:
            if key in self.fields:
                self.baseline[key] = deepcopy(patch[key])

    def target(self, key):
        field = self.fields.get(key)
        if isinstance(field, tuple):
            return (
                self.page.competence_checkboxes
                if field[0] == "competencies"
                else self.page.llm_role_combos
            ).get(field[1])
        target = getattr(self.page, self.controls.get(field, ""), None)
        return target if isinstance(target, QWidget) else None


class ControlBinding:
    def __init__(self, page, controls, *, after_sync=None):
        self.page, self.controls, self.after_sync = page, controls, after_sync
        self.fields = {key: key for key in controls}
        self.baseline = deepcopy(self.values())

    def values(self):
        return {key: deepcopy(accessor[0]()) for key, accessor in self.controls.items()}

    def target(self, key):
        target = self.controls[key][2] if key in self.controls else None
        return target() if callable(target) else target

    def validate_projection(self, patch):
        for key, value in patch.items():
            accessor = self.controls[key]
            if len(accessor) > 3:
                accessor[3](value)
            else:
                validate_control(self.target(key), value)

    def sync(self, patch):
        changed = {key: value for key, value in patch.items() if key in self.controls}
        if not changed:
            return
        blockers = [
            QSignalBlocker(w) for w in [self.page, *self.page.findChildren(QWidget)]
        ]
        try:
            for key, value in changed.items():
                self.controls[key][1](deepcopy(value))
            if self.after_sync:
                self.after_sync(changed)
        finally:
            del blockers
        values = self.values()
        self.baseline.update({k: deepcopy(values[k]) for k in changed})


def control(widget):
    from PySide6.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QLineEdit,
        QPlainTextEdit,
        QTextEdit,
        QKeySequenceEdit,
    )

    if isinstance(widget, QAbstractButton):
        return widget.isChecked, widget.setChecked, widget
    if isinstance(widget, QComboBox):

        def select(value):
            index = widget.findData(value)
            if index < 0:
                index = widget.findText(str(value))
            if index < 0:
                raise AgentSettingError("ui_value_unavailable")
            widget.setCurrentIndex(index)

        return widget.currentData, select, widget
    if isinstance(widget, QLineEdit):
        return widget.text, widget.setText, widget
    if isinstance(widget, (QPlainTextEdit, QTextEdit)):
        return widget.toPlainText, widget.setPlainText, widget
    if isinstance(widget, QKeySequenceEdit):
        from PySide6.QtGui import QKeySequence

        return (
            lambda: widget.keySequence().toString(),
            lambda v: widget.setKeySequence(QKeySequence.fromString(v)),
            widget,
        )
    if hasattr(widget, "set_value"):
        return widget.value, widget.set_value, widget
    return widget.value, widget.setValue, widget


def affected_patch(binding, patch, registry):
    result = {}
    for field in binding.fields:
        if field in patch:
            result[field] = patch[field]
            continue
        for parent, value in patch.items():
            if field.startswith(parent + "."):
                spec = registry.get(field)
                missing = object()
                child = get_nested(value, field[len(parent) + 1 :], missing)
                if child is missing:
                    if spec is None or not spec.has_default:
                        raise AgentSettingError("ui_binding_unavailable")
                    child = spec.default_value()
                result[field] = child
                break
    normalizer = getattr(binding, "normalize_projection", None)
    return normalizer(result) if normalizer else result


def validate_control(widget, value):
    """Reject UI values that would disappear or clamp before any disk write."""
    from PySide6.QtWidgets import QComboBox, QSpinBox, QDoubleSpinBox, QSlider

    if isinstance(widget, QComboBox):
        if widget.findData(value) < 0 and widget.findText(str(value)) < 0:
            raise AgentSettingError("ui_value_unavailable")
    numeric = getattr(widget, "_spin", widget)
    if isinstance(numeric, (QSpinBox, QDoubleSpinBox, QSlider)):
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not numeric.minimum() <= value <= numeric.maximum()
        ):
            raise AgentSettingError("ui_value_out_of_range")
        if isinstance(numeric, (QSpinBox, QSlider)) and value != int(value):
            raise AgentSettingError("ui_value_precision")
        if (
            isinstance(numeric, QDoubleSpinBox)
            and not hasattr(widget, "set_value")
            and round(value, numeric.decimals()) != value
        ):
            raise AgentSettingError("ui_value_precision")


def prepare_bindings(bindings, manager, patch):
    """Reject targeted drafts and impossible projections before persistence."""
    bound = set()
    for binding in bindings:
        projected = affected_patch(binding, patch, manager._settings_registry)
        if not projected:
            continue
        current = binding.values()
        stored_values = (
            binding.stored_values() if hasattr(binding, "stored_values") else None
        )
        for key in projected:
            stored = (
                stored_values.get(key, binding.baseline[key])
                if stored_values is not None
                else manager.get_setting(key, binding.baseline[key])
            )
            if current[key] != binding.baseline[key] and current[key] != stored:
                raise AgentSettingError("ui_draft_conflict")
            bound.add(key)
        binding.validate_projection(projected)
    return bound


def stored_projection(binding, manager, patch):
    projected = affected_patch(binding, patch, manager._settings_registry)
    if not projected:
        return {}
    stored = binding.stored_values() if hasattr(binding, "stored_values") else None
    return {
        key: (
            stored.get(key, binding.baseline[key])
            if stored is not None
            else manager.get_setting(key, binding.baseline[key])
        )
        for key in projected
    }


def sync_bindings(bindings, manager, patch):
    # A previous owner callback can change the store reentrantly. Never push the
    # old receipt into a later form when it no longer describes saved values.
    for binding in bindings:
        expected = affected_patch(binding, patch, manager._settings_registry)
        if not expected:
            continue
        stored = stored_projection(binding, manager, patch)
        if any(stored[key] != value for key, value in expected.items()):
            prepare_bindings([binding], manager, stored)
            binding.sync(stored)
        else:
            binding.sync(expected)
