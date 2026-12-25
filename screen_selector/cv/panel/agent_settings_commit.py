"""Project committed preferences into live CV controls without running CV."""
from contextlib import nullcontext

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QAbstractButton, QWidget
from shiboken6 import isValid

from ui_common.application_surfaces import application_surface_registry
from settings_core.stores import get_nested
from .settings_access import AUTO_COMPUTE_COST_KEY, AUTO_RECALCULATE_RESULT_KEY


_CONTROLS = {
    AUTO_COMPUTE_COST_KEY: "auto_compute_cost_chk",
    AUTO_RECALCULATE_RESULT_KEY: "auto_recalculate_result_chk",
}


def apply_committed_preferences(window, values):
    """Use only registered owners; do not reload algorithm/editor drafts."""
    manager = getattr(window, "settings_manager", None)
    affected = {key for key in _CONTROLS
                if any(key == parent or key.startswith(parent + ".") for parent in values)}
    if manager is None or not affected:
        return []
    registry = application_surface_registry()
    if registry is None:
        return []
    applied = set()
    for surface in registry.surfaces(manager):
        if surface.kind != "selector":
            continue
        owner = surface.owner()
        panel = getattr(owner, "cv_panel_widget", None)
        if (not isinstance(panel, QWidget) or not isValid(panel)
                or getattr(panel, "_cv_shutdown", False)):
            continue
        for key in affected:
            control = getattr(panel, _CONTROLS[key], None)
            if not isinstance(control, QAbstractButton):
                continue
            with getattr(manager, "_save_lock", nullcontext()):
                value = manager.get_setting(key)
                expected = _reviewed_value(key, values, manager)
                if type(value) is not bool or type(expected) is not bool or value != expected:
                    continue
                # A preference change updates the next automatic calculation's
                # decision. It does not start a calculation or overwrite the draft.
                with QSignalBlocker(control):
                    control.setChecked(value)
                if control.isChecked() == value:
                    applied.add(key)
    return sorted(applied)


def _reviewed_value(key, values, manager):
    if key in values:
        return values[key]
    for parent, value in values.items():
        if key.startswith(parent + "."):
            registry = getattr(manager, "_settings_registry", None)
            spec = registry.get(key) if registry is not None else None
            default = spec.default_value() if spec is not None else None
            return get_nested(value, key[len(parent) + 1:], default)
    return None
