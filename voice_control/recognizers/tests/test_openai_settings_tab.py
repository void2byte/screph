import pytest
from PySide6.QtWidgets import QApplication, QLineEdit

from voice_control.ui.settings_tabs import openai_settings_tab as tab_module
from voice_control.ui.settings_tabs.openai_settings_tab import OpenAISettingsTab
from voice_control.recognizers.openai_recognizer import _api_key_fingerprint


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def test_empty_voice_override_key_deletes_stale_secret_and_fails(monkeypatch):
    deleted = []

    monkeypatch.setattr(tab_module, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        tab_module,
        "delete_secret",
        lambda key: deleted.append(key) or True,
    )

    with pytest.raises(RuntimeError, match="stale voice secret"):
        OpenAISettingsTab._save_voice_override_key(None, "")

    assert deleted == ["VOICE_OPENAI_API_KEY"]


def test_voice_override_key_save_rejects_secret_store_mismatch(monkeypatch):
    monkeypatch.setattr(tab_module, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(tab_module, "set_secret", lambda _key, _value: True)
    monkeypatch.setattr(
        tab_module,
        "get_secret",
        lambda _key, _default="": "stale-secret",
    )

    with pytest.raises(RuntimeError) as exc_info:
        OpenAISettingsTab._save_voice_override_key(None, "fresh-secret")

    message = str(exc_info.value)
    assert "field_fingerprint=" in message
    assert "saved_fingerprint=" in message
    assert "fresh-secret" not in message
    assert "stale-secret" not in message


def test_api_key_visibility_buttons_toggle_echo_mode_without_changing_key(qt_app):
    tab = OpenAISettingsTab()
    tab.use_separate_key_checkbox.setChecked(True)
    tab._update_openai_controls_state()
    tab.voice_key_edit.setText("voice-secret")
    tab.provider_key_edit.setText("provider-secret")

    tab.voice_key_visibility_button.click()
    tab.provider_key_visibility_button.click()

    assert tab.voice_key_edit.echoMode() == QLineEdit.EchoMode.Normal
    assert tab.provider_key_edit.echoMode() == QLineEdit.EchoMode.Normal
    assert tab.voice_key_edit.text() == "voice-secret"
    assert tab.provider_key_edit.text() == "provider-secret"

    tab.voice_key_visibility_button.click()
    tab.provider_key_visibility_button.click()

    assert tab.voice_key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert tab.provider_key_edit.echoMode() == QLineEdit.EchoMode.Password
    tab.deleteLater()


def test_api_key_fingerprint_is_stable_and_does_not_expose_secret():
    secret = "sk-test-secret-value"

    fingerprint = _api_key_fingerprint(secret)

    assert fingerprint == _api_key_fingerprint(secret)
    assert fingerprint != _api_key_fingerprint("sk-other-secret")
    assert secret not in fingerprint
    assert len(fingerprint) == 12
