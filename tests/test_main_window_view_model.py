from gui.main_window_view_model import MainWindowSettingsViewModel


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value


def test_main_window_view_model_loads_startup_and_window_state():
    manager = _FakeSettingsManager(
        {
            "ui.last_settings_page": "4",
            "main.startup_surface": "settings",
        }
    )

    view_model = MainWindowSettingsViewModel.load(manager)

    assert view_model.last_settings_page == 4
    assert view_model.startup_surface == "settings"


def test_main_window_view_model_persists_normalized_last_page():
    manager = _FakeSettingsManager()
    view_model = MainWindowSettingsViewModel().with_last_settings_page(-3)

    view_model.persist_last_settings_page(manager)

    assert manager.values["ui.last_settings_page"] == 0
