"""Schema provider for GUI-owned user settings."""

from __future__ import annotations

from typing import Any

from gui.tray_preferences import (
    TRAY_PREFERENCE_CHOICES,
    TRAY_PREFERENCE_VALIDATORS,
    nested_preferences,
    preference_defaults,
)

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


GUI_USER_DEFAULTS: dict[str, Any] = {
    "general": {
        "simplified_mode": False,
    },
    "ui": {
        "theme": "system",
        "last_settings_page": 0,
    },
    "language": "ru_RU",
    "updates": {
        "auto_check_on_startup": True,
        "startup_delay_ms": 4000,
        "check_interval_hours": 24,
        "last_auto_check_at": "",
        "last_prompted_version": "",
    },
}


GUI_USER_DEFAULTS.update(nested_preferences(preference_defaults()))


_CHOICES: dict[str, tuple[Any, ...]] = {
    "ui.theme": ("system", "light", "dark"),
    "language": ("ru_RU", "en_US", "zh_CN"),
}
_CHOICES.update(TRAY_PREFERENCE_CHOICES)


def _non_negative(value: int) -> bool:
    return int(value) >= 0


def _positive(value: int) -> bool:
    return int(value) > 0


_VALIDATORS = {
    "ui.last_settings_page": _non_negative,
    "updates.startup_delay_ms": _positive,
    "updates.check_interval_hours": _positive,
}
_VALIDATORS.update(TRAY_PREFERENCE_VALIDATORS)


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="gui",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=f"GUI setting {key}.",
    )


def iter_gui_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(GUI_USER_DEFAULTS):
        specs.append(_spec(key, default))
    return tuple(specs)


def get_gui_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="gui",
        specs=iter_gui_specs(),
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
