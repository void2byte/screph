from gui.settings_view_model import SettingsViewModel


class _FakeSettingsManager:
    def __init__(self, values):
        self.values = dict(values)
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append((key, default, expected_type))
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def test_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "ui.theme": "light",
            "updates.auto_check_on_startup": False,
        }
    )

    view_model = SettingsViewModel.load(manager)

    assert view_model.theme == "light"
    assert view_model.to_settings_dict() == {
        "ui": {"theme": "light"},
    }
    assert manager.calls[0] == ("ui.theme", "system", str)


def test_settings_view_model_normalizes_unknown_theme_to_system():
    manager = _FakeSettingsManager({"ui.theme": "neon"})

    view_model = SettingsViewModel.load(manager)

    assert view_model.theme == "system"
    assert view_model.with_theme("DARK").theme == "dark"
