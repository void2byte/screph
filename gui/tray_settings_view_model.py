"""Validated settings projection; persistence writes only an addressed patch."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from gui.settings_schema import iter_gui_specs
from gui.tray_preferences import TRAY_PREFERENCE_DEFAULTS, nested_preferences
from screen_selector.settings_schema import iter_screen_selector_specs
from settings_core import SettingsValidationError

EXISTING_NOTIFICATION_KEYS = (
    "notifications.show_on_startup", "notifications.show_on_capture",
    "notifications.show_on_save",
)
PAGE_PREFERENCE_KEYS = (*TRAY_PREFERENCE_DEFAULTS, *EXISTING_NOTIFICATION_KEYS)
PAGE_SETTING_KEYS = PAGE_PREFERENCE_KEYS


def page_specs():
    specs = {spec.key: spec for spec in (
        *iter_gui_specs(), *iter_screen_selector_specs(),
    )}
    return {key: specs[key] for key in PAGE_SETTING_KEYS}


@dataclass(frozen=True)
class TraySettingsViewModel:
    values: dict[str, Any]

    @classmethod
    def defaults(cls) -> "TraySettingsViewModel":
        return cls({key: spec.default_value() for key, spec in page_specs().items()})

    @classmethod
    def load(cls, settings_manager) -> "TraySettingsViewModel":
        values = {
            key: settings_manager.get_setting(key, spec.default_value(), expected_type=spec.value_type)
            for key, spec in page_specs().items()
        }
        return cls.validated(values)

    @classmethod
    def validated(cls, values: dict[str, Any]) -> "TraySettingsViewModel":
        specs = page_specs()
        checked = {}
        for key, value in values.items():
            if key not in specs:
                raise SettingsValidationError(f"Unknown tray page setting: {key}")
            checked[key] = specs[key].validate(deepcopy(value))
        return cls(checked)

    def with_values(self, patch: dict[str, Any]) -> "TraySettingsViewModel":
        return self.validated({**self.values, **deepcopy(patch)})

    def to_settings_dict(self, keys=None) -> dict[str, Any]:
        selected = self.values if keys is None else keys
        return nested_preferences({key: self.values[key] for key in selected})

    def persist(self, settings_manager, keys=None) -> bool:
        validated = self.validated(self.values)
        return bool(settings_manager.update_settings(validated.to_settings_dict(keys)))
