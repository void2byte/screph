from pathlib import Path

from gui.ide_interaction_view_model import persist_bridge_extension_consent
from ide_interaction.launcher_settings import (
    CODEX_VSCODE_NAMESPACE,
    CONSENT_ACCEPTED,
    CONSENT_DECLINED,
    CONSENT_UNSET,
    PEARAI_NAMESPACE,
    load_bridge_extension_consent,
    load_codex_vscode_launcher_settings,
    load_pearai_launcher_settings,
    save_bridge_extension_consent,
)
from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append(("get", key, default, expected_type))
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.calls.append(("set", key, value))
        self.values[key] = value
        return True


class _LegacyShapeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None):
        return self.values.get(key, default)


class _BrokenReadSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


class _BrokenSaveSettingsManager:
    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings save failed")


def test_ide_launcher_settings_load_pearai_runtime_payload():
    manager = _FakeSettingsManager(
        {
            "pearai.executable_path": " C:/PearAI/PearAI.exe ",
            "pearai.workspace": " D:/Work/Pear ",
            "pearai.extra_args": "--trace 'two words'",
        }
    )

    settings = load_pearai_launcher_settings(manager, context="unit pearai")

    assert settings.namespace == PEARAI_NAMESPACE
    assert settings.executable_path == "C:/PearAI/PearAI.exe"
    assert settings.workspace == Path("D:/Work/Pear")
    assert settings.extra_args == ("--trace", "two words")


def test_ide_launcher_settings_load_codex_runtime_payload_from_legacy_shape():
    manager = _LegacyShapeSettingsManager(
        {
            "codex_vscode.executable_path": "C:/VSCode/Code.exe",
            "codex_vscode.workspace": "D:/Work/Codex",
            "codex_vscode.extra_args": "--reuse-window",
        }
    )

    settings = load_codex_vscode_launcher_settings(manager, context="unit codex")

    assert settings.namespace == CODEX_VSCODE_NAMESPACE
    assert settings.executable_path.endswith("Code.exe")
    assert settings.workspace == Path("D:/Work/Codex")
    assert settings.extra_args == ("--reuse-window",)


def test_ide_launcher_settings_report_read_error_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = load_pearai_launcher_settings(
        _BrokenReadSettingsManager(),
        context="unit pearai broken read",
    )

    assert settings.executable_path == ""
    assert settings.workspace_text == IDE_INTERACTION_USER_DEFAULTS["pearai"][
        "workspace"
    ]
    assert any(
        issue.key == "pearai.executable_path"
        and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )


def test_ide_launcher_settings_report_invalid_extra_args_fallback():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = load_pearai_launcher_settings(
        _FakeSettingsManager({"pearai.extra_args": "--broken 'quote"}),
        context="unit pearai invalid args",
    )

    assert settings.extra_args == ("--broken", "'quote")
    assert any(
        issue.key == "pearai.extra_args" and issue.reason == "invalid_value"
        for issue in reporter.issues()
    )


def test_ide_launcher_bridge_consent_load_save_and_view_model_wrapper():
    manager = _FakeSettingsManager()

    assert (
        load_bridge_extension_consent(manager, PEARAI_NAMESPACE)
        == CONSENT_UNSET
    )
    assert save_bridge_extension_consent(manager, PEARAI_NAMESPACE, True) is True
    assert manager.values["pearai.bridge_extension_consent"] == CONSENT_ACCEPTED

    persist_bridge_extension_consent(manager, CODEX_VSCODE_NAMESPACE, False)
    assert (
        manager.values["codex_vscode.bridge_extension_consent"]
        == CONSENT_DECLINED
    )


def test_ide_launcher_bridge_consent_reports_invalid_and_save_error():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    manager = _FakeSettingsManager(
        {"pearai.bridge_extension_consent": "maybe"}
    )

    assert (
        load_bridge_extension_consent(
            manager,
            PEARAI_NAMESPACE,
            context="unit invalid consent",
        )
        == CONSENT_UNSET
    )
    assert (
        save_bridge_extension_consent(
            _BrokenSaveSettingsManager(),
            PEARAI_NAMESPACE,
            False,
            context="unit broken consent save",
        )
        is False
    )
    assert any(
        issue.key == "pearai.bridge_extension_consent"
        and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )
    assert any(
        issue.key == "pearai.bridge_extension_consent"
        and issue.reason == "save_failed"
        for issue in reporter.issues()
    )


def test_ide_launchers_use_typed_settings_boundary():
    paths = [
        Path("ide_interaction/pearai/pearai_launcher.py"),
        Path("ide_interaction/codex_vscode/codex_vscode_launcher.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source
        assert "SettingsManager.instance()" not in source
        assert "settings_modules.settings_manager" not in source
