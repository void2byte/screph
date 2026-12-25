"""Explicit lifetime port for a standalone Capture settings draft."""

from weakref import ref

from PySide6.QtCore import QThread
from shiboken6 import isValid
from settings_modules.agent_settings import AgentSettingError
from settings_modules.settings_projections import settings_projection_registry
from settings_modules.control_bindings import (
    prepare_bindings,
    sync_bindings,
    stored_projection,
    affected_patch,
)
from .agent_bindings import bind_capture


class CaptureSettingsProjection:
    def __init__(self, window):
        self._window = ref(window)
        self.manager = window.editor._settings_manager
        self.bindings = bind_capture(window.editor)
        self.active = False
        reference = ref(self)

        def destroyed(*_args):
            port = reference()
            if port is not None:
                port.deactivate()

        window.destroyed.connect(destroyed)

    def is_active(self):
        window = self._window()
        if not self.active or window is None or not isValid(window):
            return False
        if window.thread() != QThread.currentThread():
            raise AgentSettingError("projection_wrong_thread")
        return isValid(window.editor)

    def activate(self):
        if self.manager is not None:
            self.active = True
            settings_projection_registry.register(self)

    def deactivate(self):
        self.active = False
        settings_projection_registry.unregister(self)

    def refresh_owner_snapshot(self):
        window = self._window()
        values = {
            key: self.manager.get_setting(key, binding.baseline[key])
            for binding in self.bindings
            for key in binding.fields
            if key.startswith("capture.")
        }
        window.capture_settings.apply_committed_settings(
            values, settings_manager=self.manager
        )

    def reset_baseline(self):
        window = self._window()
        self.bindings = bind_capture(window.editor)

    def prepare(self, patch):
        if self.is_active():
            return prepare_bindings(self.bindings, self.manager, patch)
        return set()

    def sync(self, patch):
        if not self.is_active():
            return {"projected_keys": [], "model_applied_keys": []}
        window = self._window()
        editor = window.editor
        expected = {
            key: value
            for binding in self.bindings
            for key, value in affected_patch(
                binding, patch, self.manager._settings_registry
            ).items()
        }
        stored = {
            key: value
            for binding in self.bindings
            for key, value in stored_projection(binding, self.manager, patch).items()
        }
        if any(stored[key] != value for key, value in expected.items()):
            prepare_bindings(self.bindings, self.manager, stored)
            sync_bindings(self.bindings, self.manager, stored)
            editor.capture_settings.apply_committed_settings(
                stored, settings_manager=self.manager
            )
            if self.is_active():
                editor._refresh_current_settings_from_widgets()
                window.current_settings = editor.current_settings
            return {
                "projected_keys": [],
                "model_applied_keys": [],
                "skipped": "receipt_superseded",
            }
        keys = prepare_bindings(self.bindings, self.manager, patch)
        sync_bindings(self.bindings, self.manager, patch)
        if not self.is_active():
            return {"projected_keys": [], "model_applied_keys": []}
        model_keys = editor.capture_settings.apply_committed_settings(
            patch, settings_manager=self.manager
        )
        if not self.is_active():
            return {"projected_keys": [], "model_applied_keys": []}
        # Reentrant model observers may perform a native save. Preserve that
        # newer target in this form so its later manual Save cannot revert it.
        latest = {
            key: value
            for binding in self.bindings
            for key, value in stored_projection(binding, self.manager, patch).items()
        }
        prepare_bindings(self.bindings, self.manager, latest)
        for binding in self.bindings:
            binding.sync(
                {key: value for key, value in latest.items() if key in binding.fields}
            )
        # This snapshot describes the preserved UI draft, not a new save.
        editor._refresh_current_settings_from_widgets()
        window.current_settings = editor.current_settings
        actual = {
            key: value
            for binding in self.bindings
            for key, value in binding.values().items()
        }
        verified = sorted(
            key
            for key in keys
            if actual.get(key) == expected.get(key)
            and latest.get(key) == expected.get(key)
        )
        return {"projected_keys": verified, "model_applied_keys": list(model_keys)}
