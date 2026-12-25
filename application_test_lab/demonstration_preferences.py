"""User-owned presentation defaults, captured when a demonstration plan starts."""
from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope


CHARACTER_ENABLED_KEY = "demonstrations.character_enabled"
CHARACTER_ENABLED_DEFAULT = True
JOKES_ENABLED_KEY = "demonstrations.jokes_enabled"
JOKES_ENABLED_DEFAULT = False


def get_demonstration_preferences_provider():
    return SettingsProvider(owner="application_test_lab", specs=(SettingSpec(
        key=CHARACTER_ENABLED_KEY, value_type=bool, default=CHARACTER_ENABLED_DEFAULT,
        scope=SettingsScope.USER, owner="application_test_lab",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description="Show the Screph character in newly launched demonstration plans.",
    ), SettingSpec(
        key=JOKES_ENABLED_KEY, value_type=bool, default=JOKES_ENABLED_DEFAULT,
        scope=SettingsScope.USER, owner="application_test_lab",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description="Use contextual instructional jokes in newly launched demonstration plans.",
    )))


class DemonstrationPreferences:
    def __init__(self, settings_manager=None):
        if settings_manager is None:
            from settings_modules.settings_manager import SettingsManager
            settings_manager = SettingsManager.instance()
        self.settings = settings_manager

    def character_enabled(self):
        self.settings.reload_if_changed()
        return self.settings.get_setting(CHARACTER_ENABLED_KEY, expected_type=bool)

    def set_character_enabled(self, enabled):
        return self.settings.set_setting(CHARACTER_ENABLED_KEY, enabled)

    def jokes_enabled(self):
        self.settings.reload_if_changed()
        return self.settings.get_setting(JOKES_ENABLED_KEY, expected_type=bool)

    def set_jokes_enabled(self, enabled):
        return self.settings.set_setting(JOKES_ENABLED_KEY, enabled)
