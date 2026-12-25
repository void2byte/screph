import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from PySide6.QtWidgets import QApplication, QMessageBox

from settings_modules import settings_manager as settings_manager_module
from settings_modules import settings_fallback_notifier
from settings_modules.settings_fallback_notifier import SettingsFallbackNotice
from settings_modules.settings_manager import SettingsManager
from settings_core.issues import get_settings_issue_reporter


_APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize("shown_before_failure", [0, 1])
def test_pending_notices_survive_failed_flush_and_are_delivered_once(
    monkeypatch, shown_before_failure,
):
    settings_fallback_notifier.clear_settings_fallback_notices_for_tests()
    monkeypatch.setattr(settings_fallback_notifier, "_try_show_notice", lambda *_args: False)
    keys = ["queue.first", "queue.second", "queue.third"]
    shown = []

    def show_until_failure(notice, parent=None):
        if len(shown) == shown_before_failure:
            return False
        shown.append(notice.key)
        return True

    try:
        for key in keys:
            settings_fallback_notifier.report_settings_default_fallback(key=key, message=key)
        monkeypatch.setattr(settings_fallback_notifier, "_try_show_notice", show_until_failure)
        settings_fallback_notifier.flush_pending_settings_fallback_notices()
        assert shown == keys[:shown_before_failure]

        monkeypatch.setattr(
            settings_fallback_notifier, "_try_show_notice",
            lambda notice, parent=None: shown.append(notice.key) or True,
        )
        settings_fallback_notifier.flush_pending_settings_fallback_notices()
        settings_fallback_notifier.flush_pending_settings_fallback_notices()

        assert shown == keys
    finally:
        settings_fallback_notifier.clear_settings_fallback_notices_for_tests()


def _make_local_temp_dir():
    temp_dir = Path.cwd() / f"tmp_settings_fallback_{uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=False)
    return temp_dir


def test_settings_fallback_notice_uses_non_blocking_dialog(monkeypatch):
    calls = []
    monkeypatch.setenv("QT_QPA_PLATFORM", "windows")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        "ui_common.non_blocking_dialogs.show_non_blocking_message_box",
        lambda parent, **kwargs: calls.append((parent, kwargs)),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("static QMessageBox.warning must not be used")
        ),
    )
    parent = object()
    notice = SettingsFallbackNotice(
        key="save_profile",
        title="Settings Restored From Defaults",
        message="Invalid setting value. Default value is in use.",
        details="save_profile failed custom validation",
    )

    assert settings_fallback_notifier._try_show_notice(notice, parent) is True

    assert len(calls) == 1
    dialog_parent, options = calls[0]
    assert dialog_parent is parent
    assert options["icon"] == QMessageBox.Icon.Warning
    assert options["title"] == notice.title
    assert options["text"] == notice.message
    assert options["detailed_text"] == notice.details


def test_corrupt_settings_file_reports_before_default_fallback(
    monkeypatch,
):
    temp_dir = _make_local_temp_dir()
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    try:
        settings_path = temp_dir / "settings.json"
        settings_path.write_text("{ broken json", encoding="utf-8")
        monkeypatch.setattr(
            settings_manager_module,
            "report_settings_default_fallback",
            _capture_report,
        )

        manager = SettingsManager(settings_file=str(settings_path))

        assert manager.settings
        assert captured
        assert captured[0]["key"] == "settings.load"
        assert str(settings_path) in captured[0]["details"]
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_invalid_setting_type_reports_before_default_fallback(
    monkeypatch,
):
    temp_dir = _make_local_temp_dir()
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        settings_path = temp_dir / "settings.json"
        settings_path.write_text(
            json.dumps({"logging": {"to_file": "not-bool"}}),
            encoding="utf-8",
        )

        manager = SettingsManager(settings_file=str(settings_path))
        value = manager.get_setting(
            "logging.to_file",
            False,
            expected_type=bool,
        )

        assert value is False
        assert any(
            issue.key == "logging.to_file"
            and issue.reason == "SettingsValidationError"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_missing_settings_report_defaults_that_were_recreated(monkeypatch):
    temp_dir = _make_local_temp_dir()
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    try:
        settings_path = temp_dir / "settings.json"
        settings_path.write_text(
            json.dumps({"logging": {"to_file": True}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            settings_manager_module,
            "report_settings_default_fallback",
            _capture_report,
        )

        SettingsManager(settings_file=str(settings_path))

        assert any(
            item["key"] == "settings.missing_defaults"
            for item in captured
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_first_run_without_settings_file_is_not_reported_as_incomplete(monkeypatch):
    temp_dir = _make_local_temp_dir()
    captured = []
    monkeypatch.setattr(
        settings_manager_module,
        "report_settings_default_fallback",
        lambda **kwargs: captured.append(kwargs),
    )
    try:
        settings_path = temp_dir / "settings.json"
        SettingsManager(settings_file=str(settings_path))

        assert settings_path.exists()
        assert not any(item["key"] == "settings.missing_defaults" for item in captured)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_a_setting_group_which_an_update_brought_is_added_silently(monkeypatch, tmp_path):
    captured = []
    path = tmp_path / "settings.json"
    SettingsManager(settings_file=str(path))
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["ai_agent"]["connected_agents"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(settings_manager_module, "report_settings_default_fallback",
                        lambda **values: captured.append(values))
    assert SettingsManager(settings_file=str(path)).get_setting("ai_agent.connected_agents.enabled") is True
    assert captured == []


def test_missing_optional_openai_provider_fields_are_restored_silently(monkeypatch):
    temp_dir = _make_local_temp_dir()
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    try:
        settings_path = temp_dir / "settings.json"
        manager = SettingsManager(settings_file=str(settings_path))
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
        openai = payload["voice_recognition"]["openai"]
        for key in (
            "provider_api_key",
            "api_base",
            "api_version",
            "custom_llm_provider",
            "max_retries",
        ):
            openai.pop(key, None)
        settings_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        monkeypatch.setattr(
            settings_manager_module,
            "report_settings_default_fallback",
            _capture_report,
        )

        reloaded = SettingsManager(settings_file=str(settings_path))

        assert reloaded.get_setting(
            "voice_recognition.openai.provider_api_key", "", expected_type=str
        ) == ""
        assert reloaded.get_setting(
            "voice_recognition.openai.api_base", "", expected_type=str
        ) == ""
        assert reloaded.get_setting(
            "voice_recognition.openai.api_version", "", expected_type=str
        ) == ""
        assert reloaded.get_setting(
            "voice_recognition.openai.custom_llm_provider", "", expected_type=str
        ) == ""
        assert reloaded.get_setting(
            "voice_recognition.openai.max_retries", 0, expected_type=int
        ) == 0
        assert not any(
            item["key"] == "settings.missing_defaults"
            and "voice_recognition.openai.provider_api_key"
            in str(item.get("details", ""))
            for item in captured
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_new_settings_file_uses_bool_defaults_for_cv_panel_checkboxes():
    temp_dir = _make_local_temp_dir()
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        settings_path = temp_dir / "settings.json"
        manager = SettingsManager(settings_file=str(settings_path))

        payload = json.loads(settings_path.read_text(encoding="utf-8"))

        assert manager.get_setting(
            "cv_panel.apply_to_full_image",
            False,
            expected_type=bool,
        ) is False
        assert manager.get_setting(
            "cv_panel.per_segment_color",
            False,
            expected_type=bool,
        ) is False
        assert payload["cv_panel"]["apply_to_full_image"] is False
        assert payload["cv_panel"]["per_segment_color"] is False

        issue_keys = {issue.key for issue in reporter.issues()}
        assert "cv_panel.apply_to_full_image" not in issue_keys
        assert "cv_panel.per_segment_color" not in issue_keys
    finally:
        reporter.clear()
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_legacy_null_cv_panel_checkbox_values_are_normalized_once(monkeypatch):
    temp_dir = _make_local_temp_dir()
    reporter = get_settings_issue_reporter()
    reporter.clear()
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    try:
        settings_path = temp_dir / "settings.json"
        settings_path.write_text(
            json.dumps(
                {
                    "cv_panel": {
                        "apply_to_full_image": None,
                        "per_segment_color": None,
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            settings_manager_module,
            "report_settings_default_fallback",
            _capture_report,
        )

        manager = SettingsManager(settings_file=str(settings_path))
        payload = json.loads(settings_path.read_text(encoding="utf-8"))

        assert manager.get_setting(
            "cv_panel.apply_to_full_image",
            False,
            expected_type=bool,
        ) is False
        assert manager.get_setting(
            "cv_panel.per_segment_color",
            False,
            expected_type=bool,
        ) is False
        assert payload["cv_panel"]["apply_to_full_image"] is False
        assert payload["cv_panel"]["per_segment_color"] is False
        assert any(
            item["key"] == "settings.legacy.cv_panel.apply_to_full_image"
            for item in captured
        )
        assert any(
            item["key"] == "settings.legacy.cv_panel.per_segment_color"
            for item in captured
        )

        issue_keys = {issue.key for issue in reporter.issues()}
        assert "cv_panel.apply_to_full_image" not in issue_keys
        assert "cv_panel.per_segment_color" not in issue_keys
    finally:
        reporter.clear()
        shutil.rmtree(temp_dir, ignore_errors=True)
