import logging
from pathlib import Path

import pytest

from voice_control.runtime_settings import YandexRecognizerRuntimeSettings
from voice_control.utils.safe_logging import (
    REDACTED,
    redact_sensitive_config,
    safe_config_summary,
)


def test_recursive_config_redaction_removes_nested_credentials():
    sentinel_values = {
        "api_key": "sentinel-api-key",
        "nested": {
            "iam_token": "sentinel-iam-token",
            "safe": "visible",
        },
        "items": [{"client_secret": "sentinel-client-secret"}],
    }

    redacted = redact_sensitive_config(sentinel_values)

    assert redacted == {
        "api_key": REDACTED,
        "nested": {"iam_token": REDACTED, "safe": "visible"},
        "items": [{"client_secret": REDACTED}],
    }
    assert "sentinel" not in repr(redacted)


def test_safe_config_summary_rejects_sensitive_allowlist_key():
    with pytest.raises(ValueError, match="Sensitive key"):
        safe_config_summary(
            {"api_key": "sentinel-api-key"},
            allowed_keys=("api_key",),
        )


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
