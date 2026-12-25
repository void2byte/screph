from pathlib import Path
from types import SimpleNamespace

from screen_selector.selector.settings_access import (
    FILES_PNG_COMPRESSION_KEY,
    SelectorFileSettings,
    selector_file_settings_for_window,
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


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


def test_selector_file_settings_loads_typed_png_compression():
    settings = SelectorFileSettings.load(
        _FakeSettingsManager({FILES_PNG_COMPRESSION_KEY: "9"})
    )

    assert settings.png_compression == 9


def test_selector_file_settings_reports_invalid_png_compression_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = SelectorFileSettings.load(
        _FakeSettingsManager({FILES_PNG_COMPRESSION_KEY: 42}),
        context="unit invalid selector png compression",
    )

    assert settings.png_compression == 6
    issues = [
        issue for issue in reporter.issues() if issue.key == FILES_PNG_COMPRESSION_KEY
    ]
    assert len(issues) == 1
    assert issues[0].reason == "default_fallback"
    assert issues[0].fallback_value == 6


def test_selector_file_settings_reports_read_error_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = SelectorFileSettings.load(
        _BrokenSettingsManager(),
        context="unit broken selector file settings",
    )

    assert settings.png_compression == 6
    issues = [
        issue for issue in reporter.issues() if issue.key == FILES_PNG_COMPRESSION_KEY
    ]
    assert len(issues) == 1
    assert issues[0].reason == "default_fallback"


def test_selector_file_settings_reports_missing_backend_for_host_runtime():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = selector_file_settings_for_window(
        SimpleNamespace(),
        context="unit missing selector file backend",
    )

    assert settings.png_compression == 6
    assert any(
        issue.key == "selector.files.settings_backend_missing"
        for issue in reporter.issues()
    )


def test_selector_png_compression_runtime_uses_settings_access_boundary():
    paths = [
        Path("screen_selector/selector/application/screenshot_service.py"),
        Path("screen_selector/selector/persistence/data_manager.py"),
        Path("screen_selector/cv/results/cv_saver.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert FILES_PNG_COMPRESSION_KEY not in source
        assert "get_setting(" not in source
        assert "set_setting(" not in source
