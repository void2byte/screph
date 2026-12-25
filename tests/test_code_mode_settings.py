from ide_interaction.code_mode_settings import (
    CODE_MODE_KEY,
    CodeModeSettings,
    code_mode_settings_backend_or_default,
    load_code_mode,
    save_code_mode,
)
from settings_core.issues import get_settings_issue_reporter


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
        return True


def test_code_mode_settings_loads_current_mode_and_enabled_flag():
    manager = _FakeSettingsManager(
        {
            CODE_MODE_KEY: "codex_vscode",
            "codex_vscode.enabled": 0,
        }
    )

    settings = CodeModeSettings.load(manager)

    assert settings.mode == "codex_vscode"
    assert settings.enabled_key == "codex_vscode.enabled"
    assert settings.enabled is False


def test_code_mode_settings_persists_enabled_flag_to_declared_key():
    manager = _FakeSettingsManager({CODE_MODE_KEY: "pearai"})
    settings = CodeModeSettings.load(manager).with_enabled(False)

    assert settings.persist_enabled(manager) is True
    assert manager.values["pearai.enabled"] is False


def test_code_mode_settings_loads_and_persists_code_mode():
    manager = _FakeSettingsManager({CODE_MODE_KEY: " codex_vscode "})

    assert load_code_mode(manager) == "codex_vscode"
    assert save_code_mode(manager, "PEARAI") is True
    assert manager.values[CODE_MODE_KEY] == "pearai"


def test_code_mode_settings_missing_backend_reports_and_uses_memory_adapter():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    backend = code_mode_settings_backend_or_default(
        None,
        context="unit test",
    )

    assert backend.get_setting(CODE_MODE_KEY, "") == "pearai"
    assert backend.set_setting("pearai.enabled", False) is True
    assert backend.get_setting("pearai.enabled", True, expected_type=bool) is False
    assert any(
        issue.key == "code.mode.settings_backend_missing"
        and issue.reason == "settings_backend_missing"
        for issue in reporter.issues()
    )
