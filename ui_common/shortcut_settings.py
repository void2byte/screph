"""Typed user preference for keyboard overrides, independent of Qt widgets."""

from settings_core import SettingSpec, SettingsProvider, SettingsScope

SHORTCUT_BINDINGS_KEY = "shortcuts.bindings"
GLOBAL_SHORTCUTS_ENABLED_KEY = "shortcuts.global_enabled"


def valid_bindings(value):
    return (
        isinstance(value, dict)
        and len(value) <= 512
        and all(
            isinstance(key, str)
            and 0 < len(key) <= 128
            and isinstance(sequence, str)
            and len(sequence) <= 128
            for key, sequence in value.items()
        )
    )


def get_shortcuts_provider():
    return SettingsProvider(
        owner="ui_common.shortcuts",
        specs=(
            SettingSpec(
                key=GLOBAL_SHORTCUTS_ENABLED_KEY,
                value_type=bool,
                default=True,
                scope=SettingsScope.USER,
                owner="ui_common.shortcuts",
                description="Enable system-wide shortcuts; registration requires an OS acknowledgement.",
            ),
            SettingSpec(
                key=SHORTCUT_BINDINGS_KEY,
                value_type=dict,
                default_factory=dict,
                validator=valid_bindings,
                scope=SettingsScope.USER,
                owner="ui_common.shortcuts",
                description="User overrides of module-owned keyboard commands; empty string disables a command.",
            ),
        ),
    )
