import json
from pathlib import Path

from settings_core.issues import get_settings_issue_reporter
from voice_control.runtime_paths import get_voice_model_file, get_voice_runtime_file
from voice_control.settings_defaults import get_voice_control_default_settings
from voice_control.utils import config_helper


def test_voice_runtime_paths_can_be_overridden_for_standalone_use(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))

    assert get_voice_runtime_file("voice_control_config.json") == (
        tmp_path / "voice_control_config.json"
    )
    assert get_voice_model_file("vosk-model") == tmp_path / "model" / "vosk-model"


def test_voice_defaults_are_deep_copied_and_include_streaming_flags():
    defaults = get_voice_control_default_settings()
    defaults["voice_recognition"]["streaming"]["interim_results"] = False

    fresh_defaults = get_voice_control_default_settings()

    assert fresh_defaults["voice_recognition"]["streaming"]["interim_results"] is True
    assert fresh_defaults["voice_recognition"]["streaming"]["single_utterance"] is False


def test_voice_config_helper_uses_voice_runtime_path(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))
    config_helper._voice_control_config_helper = None

    try:
        helper = config_helper.get_voice_control_config()

        assert Path(helper._config_path) == tmp_path / "voice_control_config.json"
        assert helper.get("voice_recognition.recognizer_type") == "vosk"
        assert helper.get("voice_recognition.streaming.interim_results") is True
    finally:
        config_helper._voice_control_config_helper = None


def test_voice_config_helper_reports_legacy_google_web_reset(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))
    config_path = tmp_path / "voice_control_config.json"
    config_path.write_text(
        json.dumps({"voice_recognition": {"recognizer_type": "google_web"}}),
        encoding="utf-8",
    )
    reporter = get_settings_issue_reporter()
    reporter.clear()
    config_helper._voice_control_config_helper = None

    try:
        helper = config_helper.get_voice_control_config()

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "voice.config.legacy_recognizer_type"
        ]
        assert issues
        assert issues[0].owner == "voice_control"
        assert issues[0].reason == "legacy_reset"
        assert "google_web -> vosk" in issues[0].details
        assert helper.get("voice_recognition.recognizer_type") == "vosk"
    finally:
        reporter.clear()
        config_helper._voice_control_config_helper = None
        try:
            from settings_modules.settings_fallback_notifier import (
                clear_settings_fallback_notices_for_tests,
            )

            clear_settings_fallback_notices_for_tests()
        except Exception:
            pass


def test_voice_config_helper_reports_invalid_json_and_resets_to_defaults(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))
    config_path = tmp_path / "voice_control_config.json"
    config_path.write_text("{bad json", encoding="utf-8")
    reporter = get_settings_issue_reporter()
    reporter.clear()
    config_helper._voice_control_config_helper = None

    try:
        helper = config_helper.get_voice_control_config()

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "voice.config.invalid_payload"
        ]
        assert issues
        assert issues[0].owner == "voice_control"
        assert issues[0].reason == "invalid_json"
        assert helper.get("voice_recognition.recognizer_type") == "vosk"
        assert helper.get("ui_behavior.auto_hide_on_focus_loss") is True

        saved = json.loads(config_path.read_text(encoding="utf-8"))
        assert saved["voice_recognition"]["recognizer_type"] == "vosk"
    finally:
        reporter.clear()
        config_helper._voice_control_config_helper = None
        try:
            from settings_modules.settings_fallback_notifier import (
                clear_settings_fallback_notices_for_tests,
            )

            clear_settings_fallback_notices_for_tests()
        except Exception:
            pass
