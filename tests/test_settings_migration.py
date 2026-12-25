import json
import os
from pathlib import Path

from settings_modules import settings_manager as settings_manager_module
from settings_modules.settings_manager import SettingsManager


def test_settings_manager_drops_unsupported_legacy_recognizers(tmp_path, monkeypatch):
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(
        settings_manager_module,
        "report_settings_default_fallback",
        _capture_report,
    )

    legacy = {
        "recognizers": {
            "yandex": {"api_key": "X", "model": "general", "language": "ru-RU"},
            "vosk": {
                "model_path": "model/vosk",
                "language": "ru",
                "sample_rate": 16000,
            },
            "backend": {"api_url": "http://127.0.0.1:8000/api/recognize/"},
        }
    }
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Load with manager pointing to temp file
    mgr = SettingsManager(str(settings_file))

    vr = mgr.get_setting("voice_recognition", {})
    assert (
        isinstance(vr, dict) and vr
    ), "voice_recognition provider defaults should exist after reset"
    assert vr["recognizer_type"] == "vosk"
    assert vr["yandex"]["api_key"] == ""
    assert vr["vosk"]["language"] == "ru"
    assert (
        mgr.get_setting("recognizers", None) is None
    ), "legacy 'recognizers' block should be removed"
    assert any(item["key"] == "settings.legacy.recognizers" for item in captured)


def test_settings_manager_drops_legacy_secure_settings_block(tmp_path, monkeypatch):
    captured = []

    def _capture_report(**kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(
        settings_manager_module,
        "report_settings_default_fallback",
        _capture_report,
    )

    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "secure": {
                    "tokens": {
                        "access_token": "encrypted-but-still-in-settings"
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    mgr = SettingsManager(str(settings_file))
    saved = json.loads(settings_file.read_text(encoding="utf-8"))

    assert mgr.get_setting("secure", None) is None
    assert "secure" not in saved
    assert any(item["key"] == "settings.legacy.secure" for item in captured)
