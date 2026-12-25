"""Screph settings-registry mirror of the input library's own setting specs.

The library (``screph_input.settings_specs``) validates its settings itself;
this module exposes the same specs as ``settings_core`` contracts so the
application registry, agents and the settings history see them, and it
installs the settings-history journal into the library.
"""

from __future__ import annotations

from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsRegistry, SettingsScope
from screph_input import settings_specs as specs

OWNER = "input_emulation"


def _mirror(spec: specs.InputSettingSpec) -> SettingSpec:
    return SettingSpec(
        key=spec.key,
        value_type=spec.value_type,
        default=spec.default,
        validator=spec.validator,
        choices=spec.choices,
        scope=SettingsScope.USER,
        owner=OWNER,
        fallback_policy=FallbackPolicy.FAIL_CLOSED,
        description=spec.description,
    )


MOUSE_TRACKS_FILE_SPEC = _mirror(specs.MOUSE_TRACKS_FILE_SPEC)
TYPING_SPECS = tuple(_mirror(spec) for spec in specs.TYPING_SPECS)
REPLAY_TIMEOUT_SPEC = _mirror(specs.REPLAY_TIMEOUT_SPEC)
ACK_TIMEOUT_SPEC = _mirror(specs.ACK_TIMEOUT_SPEC)
SAFETY_STARTUP_SPEC = _mirror(specs.SAFETY_STARTUP_SPEC)
CLICK_HOLD_SPEC = _mirror(specs.CLICK_HOLD_SPEC)


def get_input_emulation_provider() -> SettingsProvider:
    return SettingsProvider(owner=OWNER, specs=tuple(_mirror(spec) for spec in specs.ALL_SPECS))


def history_registry(values: dict) -> SettingsRegistry:
    """Registry that types every stored input key, for history redaction."""
    registry = SettingsRegistry()
    registry.register_provider(get_input_emulation_provider())
    for dotted, value in values.items():
        if registry.get(dotted) is None:
            registry.register(SettingSpec(key=dotted, value_type=type(value), default=value, owner=OWNER))
    return registry


class _ScrephSettingsHistory:
    """Adapts the library's raw before/after values to Screph's settings journal."""

    def track_write(self, section, before, after, *, apply_boundaries=None):
        from settings_modules.change_history import get_settings_history, safe_settings_values

        registry = history_registry({**before, **after})
        safe_before = safe_settings_values({specs.SECTION: _plain(before)}, registry)
        safe_after = safe_settings_values({specs.SECTION: _plain(after)}, registry)
        return get_settings_history().track_write(section, safe_before, safe_after,
                                                  apply_boundaries=apply_boundaries)


def _plain(values: dict) -> dict:
    return {dotted.split(".", 1)[1]: value for dotted, value in values.items()}


def install_settings_history() -> None:
    """Journal every library settings write in Screph's settings history."""
    from screph_input.settings import register_settings_history

    register_settings_history(_ScrephSettingsHistory)
