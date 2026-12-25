"""Finite read-only appearance preferences for contributed workspace UI."""
from copy import deepcopy

PUBLIC_KEYS = ("language", "ui.theme")


class AppearancePreferencesPort:
    def __init__(self, settings_manager, require_active):
        self._settings = settings_manager
        self._guard = require_active

    def describe(self):
        self._guard()
        from gui.settings_schema import get_gui_provider

        specs = {spec.key: spec for spec in get_gui_provider().specs}
        return {"access": "read_only", "operations": {"snapshot": "read"},
                "keys": [{"key": key, "type": "str", "choices": list(specs[key].choices)}
                         for key in PUBLIC_KEYS],
                "scope": "configured_appearance", "controls_main_window": False}

    def snapshot(self):
        self._guard()
        return {"access": "read_only", "values": {key: deepcopy(self._settings.get_setting(key))
                                                   for key in PUBLIC_KEYS}}


def build_plugin_services(settings_manager):
    if settings_manager is None:
        return {}
    return {"settings.appearance": lambda guard: AppearancePreferencesPort(settings_manager, guard)}


__all__ = ["AppearancePreferencesPort"]
