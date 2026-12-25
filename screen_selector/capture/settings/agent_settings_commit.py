"""Committed preferences reach explicitly registered live Capture owners."""
from copy import deepcopy
from contextlib import nullcontext

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid
from settings_core.stores import get_nested

from ..domain.capture_settings import CaptureSettings, _provider_values


_GROUPS = {
    "buffer": "buffer_settings", "export": "export_settings",
    "playback": "playback_settings", "source": "source_settings",
    "scope": "capture_scope_settings", "image_series": "image_series_settings",
    "user_actions": "user_action_logging_settings", "action_sequence": "action_sequence_settings",
    "automation_context": "automation_context_settings", "timeline": "action_timeline_settings",
    "input_diagnostics": "input_diagnostics_settings", "privacy": "privacy_settings",
    "action_cv": "action_cv_consumer_settings",
}


def apply_model_commit(model, values):
    """Reuse validation/setters; observers see all affected groups together."""
    manager = model._settings_manager
    with getattr(manager, "_save_lock", nullcontext()):
        return_state = _project_locked(model, values)
    if return_state is None:
        return ()
    candidates, before, after, fields = return_state
    # Loading/persistence suppression has ended before invoking consumers. A
    # reentrant native setter is an ordinary user operation and must persist.
    for field in fields:
        if not isValid(model):
            return ()
        if before[field] == after[field] or model.get_settings_dict()[field] != after[field]:
            continue
        if field == "export_settings" and before[field]["auto_save"] != after[field]["auto_save"]:
            model.auto_save_changed.emit(model.auto_save)
            if not isValid(model):
                return ()
        name = "recording_strategy_changed" if field == "recording_strategy" else field + "_changed"
        getattr(model, name).emit(getattr(model, field))
    if not isValid(model):
        return ()
    with getattr(manager, "_save_lock", nullcontext()):
        persisted = dict(_provider_values(model._load_from_settings_manager()))
        projected = dict(_provider_values(model.get_settings_dict()))
        return tuple(key for key, value in candidates.items()
                     if projected[key] == value and persisted[key] == value)


def _project_locked(model, values):
    stored = model._load_from_settings_manager()
    missing = object()
    candidates = {}
    for key, persisted in _provider_values(stored):
        for changed, expected in values.items():
            if key == changed or key.startswith(changed + "."):
                if key != changed:
                    expected = get_nested(expected, key[len(changed) + 1:], missing) if isinstance(expected, dict) else missing
                if expected == persisted:
                    candidates[key] = persisted
                break
    if not candidates:
        return None
    patch = {}
    for key, value in candidates.items():
        parts = key.split(".")
        if len(parts) == 2:
            patch[parts[1]] = value
        else:
            patch.setdefault(_GROUPS[parts[1]], {})[parts[2]] = value
    before = deepcopy(model.get_settings_dict())
    loading = model._loading
    model._loading = True
    try:
        with QSignalBlocker(model):
            model.load_from_dict(patch)
        after = deepcopy(model.get_settings_dict())
        projected = dict(_provider_values(model.get_settings_dict()))
        verified = tuple(key for key, value in candidates.items() if projected[key] == value)
        model._pending_persistence_keys.difference_update(verified)
        return {key: candidates[key] for key in verified}, before, after, tuple(patch)
    finally:
        model._loading = loading


def apply_committed_preferences(window, values):
    """No ambient discovery or separate AdvancedSettingsWindow participation."""
    affected = {key: value for key, value in values.items() if key == "capture" or key.startswith("capture.")}
    if not affected:
        return []
    from ui_common.application_surfaces import application_surface_registry

    manager = window.settings_manager
    registry = application_surface_registry()
    if registry is None:
        return []
    models = []
    for surface in registry.surfaces(manager):
        owner = surface.owner()
        if surface.kind == "selector":
            capture = getattr(owner, "screen_capture_widget", None)
            if not isinstance(capture, QWidget) or not isValid(capture) or getattr(capture, "_cleanup_started", False):
                continue
            model = getattr(getattr(getattr(capture, "controller", None), "model", None), "capture_settings", None)
            models.append(model)
        elif surface.kind == "settings":
            page = getattr(owner, "cv_settings_tab", None)
            if not isinstance(page, QWidget) or not isValid(page):
                continue
            editor = getattr(getattr(page, "capture_settings_tab", None), "editor", None)
            if isinstance(editor, QWidget) and isValid(editor):
                models.append(getattr(editor, "capture_settings", None))
    seen, verified = set(), set()
    for model in models:
        if isinstance(model, CaptureSettings) and isValid(model) and id(model) not in seen:
            seen.add(id(model))
            verified.update(model.apply_committed_settings(affected, settings_manager=manager))
    return sorted(verified)
