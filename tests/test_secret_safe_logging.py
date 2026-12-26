import logging
from pathlib import Path

import pytest

from voice_control.runtime_settings import YandexRecognizerRuntimeSettings
from voice_control.utils.safe_logging import safe_config_summary


def test_log_summary_keeps_only_the_requested_fields_without_searching_in_values():
    selected = {"token_count": 4, "path": "C:/cv/input.png"}
    assert safe_config_summary({"details": selected, "other": 1}, allowed_keys=("details",)) == {"details": selected}



def test_yandex_loader_never_logs_runtime_credentials(monkeypatch, caplog):
    from voice_control.recognizer_loader import yandex_loader

    runtime_settings = YandexRecognizerRuntimeSettings(
        mode="sdk",
        auth_method="api",
        language_code="ru-RU",
        model="general",
        audio_format="lpcm",
        sample_rate_hertz=16000,
        api_key="sentinel-api-key",
        iam_token="sentinel-iam-token",
        folder_id="sentinel-folder-id",
    )
    monkeypatch.setattr(
        yandex_loader.YandexRecognizerRuntimeSettings,
        "load",
        lambda _settings_manager: runtime_settings,
    )
    monkeypatch.setattr(
        yandex_loader,
        "YandexSpeechRecognizer",
        lambda config: config,
    )

    with caplog.at_level(logging.DEBUG, logger=yandex_loader.__name__):
        result = yandex_loader.load_yandex_recognizer(object(), "medium")

    assert result["api_key"] == "sentinel-api-key"
    assert "sentinel-api-key" not in caplog.text
    assert "sentinel-iam-token" not in caplog.text
    assert "sentinel-folder-id" not in caplog.text
    assert "general" in caplog.text


@pytest.mark.skipif(not Path("WebSite/src/setup_oauth_production.py").is_file(),
                    reason="the website backend is not part of this copy")
def test_oauth_setup_scripts_do_not_render_or_write_secrets():
    for relative_path in (
        "WebSite/src/setup_oauth_production.py",
        "WebSite/src/update_oauth_security.py",
    ):
        source = Path(relative_path).read_text(encoding="utf-8")
        assert ".client_secret" not in source
        assert "Client Secret:" not in source
        assert "oauth_credentials_production" not in source

    setup_source = Path("WebSite/src/setup_oauth_production.py").read_text(
        encoding="utf-8"
    )
    assert "admin123" not in setup_source
    assert "SCREPH_BOOTSTRAP_ADMIN_PASSWORD" in setup_source
