"""Compose module-owned settings stores without copying them into the facade."""
from os import PathLike
from settings_core import SettingsRegistry
from .agent_settings import AgentSettingsService, AgentSettingError


class ApplicationSettingsService(AgentSettingsService):
    def __init__(self, manager, registry, *, include_input_profile_fields=False):
        from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.agent_settings import InputSettingsService
        from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.settings_schema import install_settings_history
        from screen_selector.cv.timeline.agent_settings import TimelineSettingsService
        from .change_history import get_settings_history
        install_settings_history()
        history = get_settings_history(manager) if isinstance(getattr(manager, "settings_path", None), (str, PathLike)) else None
        self.central = AgentSettingsService(manager, registry)
        self.input = InputSettingsService(history=history, include_profile_fields=include_input_profile_fields)
        self.timeline = TimelineSettingsService(history=history)
        combined = SettingsRegistry()
        for spec in (*registry.specs(), *self.input.registry.specs(), *self.timeline.registry.specs()):
            combined.register(spec)
        super().__init__(manager, combined)

    def _owner(self, key):
        if isinstance(key, str):
            if key.startswith("INPUT_EMULATION."):
                return self.input
            if key.startswith("timeline_module."):
                return self.timeline
        return self.central

    def read(self, key):
        return self._owner(key).read(key)

    def _patch_owner(self, patch):
        if not isinstance(patch, dict) or not patch:
            raise AgentSettingError("patch_invalid")
        owners = {self._owner(key) for key in patch}
        if len(owners) != 1:
            raise AgentSettingError("patch_multiple_stores")
        return next(iter(owners))

    def prepare(self, patch, expected_revisions):
        return self._patch_owner(patch).prepare(patch, expected_revisions)

    def apply(self, patch, expected_revisions):
        return self._patch_owner(patch).apply(patch, expected_revisions)
