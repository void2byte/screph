import logging
import importlib
from pathlib import Path

from PySide6.QtWidgets import QApplication

from settings_core.issues import get_settings_issue_reporter


def _load_settings_tab_module():
    return importlib.import_module("ide_interaction.window_commander.ui.settings_tab")


class _FakeSettingsManager:
    def __init__(self):
        self.values = {
            "window_commander.char_delay": 10,
            "window_commander.message_timeout_ms": 250,
            "window_commander.operation_timeout_s": 30,
            "window_commander.default_delay": 3,
            "window_commander.clear_after_send": True,
            "window_commander.click_duration": 100,
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def test_corrupt_window_commander_settings_reports_issue_before_defaults(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings_path = tmp_path / "ide_interaction" / "window_commander" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{not valid json", encoding="utf-8")
    settings_tab_module = _load_settings_tab_module()
    fake_manager = _FakeSettingsManager()
    reporter = get_settings_issue_reporter()
    reporter.clear()
    QApplication.instance() or QApplication([])

    try:
        tab = settings_tab_module.SettingsTab(
            logging.getLogger("test.window_commander"),
            fake_manager,
        )

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "window_commander.settings.legacy_file"
        ]
        assert issues
        assert issues[0].owner == "window_commander"
        assert issues[0].reason == "legacy_reset"
        assert str(settings_path) in issues[0].details
        assert tab.settings["char_delay"] == 10
        assert tab.settings["message_timeout_ms"] == 250
        assert not settings_path.exists()
    finally:
        reporter.clear()
        try:
            from settings_modules.settings_fallback_notifier import (
                clear_settings_fallback_notices_for_tests,
            )

            clear_settings_fallback_notices_for_tests()
        except Exception:
            pass


def test_window_commander_settings_save_uses_settings_manager(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings_tab_module = _load_settings_tab_module()
    fake_manager = _FakeSettingsManager()
    QApplication.instance() or QApplication([])
    tab = settings_tab_module.SettingsTab(
        logging.getLogger("test.window_commander"),
        fake_manager,
    )

    assert tab.save_settings(
        {
            "char_delay": 25,
            "message_timeout_ms": 400,
            "operation_timeout_s": 20,
            "default_delay": 4,
            "clear_after_send": False,
            "click_duration": 150,
        }
    )

    assert fake_manager.values["window_commander.char_delay"] == 25
    assert fake_manager.values["window_commander.message_timeout_ms"] == 400
    assert fake_manager.values["window_commander.operation_timeout_s"] == 20
    assert not (
        tmp_path / "ide_interaction" / "window_commander" / "settings.json"
    ).exists()
