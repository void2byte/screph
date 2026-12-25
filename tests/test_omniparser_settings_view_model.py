from gui.cv_settings_view_model import OmniParserSettingsViewModel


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


def test_omniparser_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "omniparser.models_dir": "C:/Models/OmniParser",
            "omniparser.gpu_enabled": 1,
        }
    )

    view_model = OmniParserSettingsViewModel.load(
        manager,
        fallback_models_dir="C:/Fallback",
    )

    assert view_model.models_dir == "C:/Models/OmniParser"
    assert view_model.gpu_enabled is True

    updated = OmniParserSettingsViewModel(
        models_dir="D:/Alt/OmniParser",
        gpu_enabled=False,
    )
    updated.persist(manager)

    assert manager.values["omniparser.models_dir"] == "D:/Alt/OmniParser"
    assert manager.values["omniparser.gpu_enabled"] is False
