from pathlib import Path

from screen_selector.selector.ui.shell.settings_access import (
    TOOLTIP_MAX_WIDTH_PX_KEY,
    TOOLTIP_SHOW_DELAY_MS_KEY,
    TOOLTIP_SPOILER_ENABLED_KEY,
    TOOLTIPS_ENABLED_KEY,
    TooltipSettings,
    save_tooltip_delay_ms,
    save_tooltip_max_width_px,
    save_tooltip_spoiler_enabled,
    save_tooltips_enabled,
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


class _BrokenReadSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


class _BrokenSaveSettingsManager:
    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings save failed")


def test_selector_shell_tooltip_settings_load_typed_values():
    settings = TooltipSettings.load(
        _FakeSettingsManager(
            {
                TOOLTIPS_ENABLED_KEY: False,
                TOOLTIP_SHOW_DELAY_MS_KEY: 250,
                TOOLTIP_MAX_WIDTH_PX_KEY: 640,
                TOOLTIP_SPOILER_ENABLED_KEY: False,
            }
        ),
        context="unit selector shell typed",
    )

    assert settings.enabled is False
    assert settings.delay_ms == 250
    assert settings.max_width_px == 640
    assert settings.spoiler_enabled is False


def test_selector_shell_tooltip_settings_report_invalid_fallbacks():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = TooltipSettings.load(
        _FakeSettingsManager(
            {
                TOOLTIPS_ENABLED_KEY: "false",
                TOOLTIP_SHOW_DELAY_MS_KEY: -1,
                TOOLTIP_MAX_WIDTH_PX_KEY: 119,
                TOOLTIP_SPOILER_ENABLED_KEY: 0,
            }
        ),
        context="unit selector shell invalid",
    )

    assert settings.enabled is True
    assert settings.delay_ms == 1000
    assert settings.max_width_px == 380
    assert settings.spoiler_enabled is True
    issue_keys = {issue.key for issue in reporter.issues()}
    assert TOOLTIPS_ENABLED_KEY in issue_keys
    assert TOOLTIP_SHOW_DELAY_MS_KEY in issue_keys
    assert TOOLTIP_MAX_WIDTH_PX_KEY in issue_keys
    assert TOOLTIP_SPOILER_ENABLED_KEY in issue_keys
    assert all(issue.reason == "default_fallback" for issue in reporter.issues())


def test_selector_shell_tooltip_settings_report_read_error_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = TooltipSettings.load(
        _BrokenReadSettingsManager(),
        context="unit selector shell broken read",
    )

    assert settings.enabled is True
    assert settings.delay_ms == 1000
    assert settings.max_width_px == 380
    assert settings.spoiler_enabled is True
    assert any(
        issue.key == TOOLTIPS_ENABLED_KEY and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )


def test_selector_shell_tooltip_settings_persist_declared_keys():
    manager = _FakeSettingsManager()

    assert save_tooltips_enabled(manager, False) is True
    assert save_tooltip_delay_ms(manager, 500) is True
    assert save_tooltip_max_width_px(manager, 420) is True
    assert save_tooltip_spoiler_enabled(manager, False) is True

    assert manager.values == {
        TOOLTIPS_ENABLED_KEY: False,
        TOOLTIP_SHOW_DELAY_MS_KEY: 500,
        TOOLTIP_MAX_WIDTH_PX_KEY: 420,
        TOOLTIP_SPOILER_ENABLED_KEY: False,
    }


def test_selector_shell_tooltip_settings_report_save_error():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    assert (
        save_tooltips_enabled(
            _BrokenSaveSettingsManager(),
            False,
            context="unit selector shell broken save",
        )
        is False
    )
    assert any(
        issue.key == TOOLTIPS_ENABLED_KEY and issue.reason == "save_failed"
        for issue in reporter.issues()
    )


def test_selector_shell_callers_use_typed_settings_boundary():
    paths = [
        Path("screen_selector/selector/ui/shell/tooltip_manager.py"),
        Path("screen_selector/selector/ui/shell/menu_builder.py"),
        Path("screen_selector/selector/ui/tools/panel.py"),
        Path("screen_selector/selector/application/code_tool_service.py"),
    ]
    forbidden_keys = [
        TOOLTIPS_ENABLED_KEY,
        TOOLTIP_SHOW_DELAY_MS_KEY,
        TOOLTIP_MAX_WIDTH_PX_KEY,
        TOOLTIP_SPOILER_ENABLED_KEY,
        "code.mode",
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source
        for key in forbidden_keys:
            assert key not in source
