import pytest
from PySide6.QtWidgets import QApplication

from utils.secret_types import SecretBackendError
from voice_control.ui.settings_tabs import yandex_settings_tab as yandex_tab_module


_APP = QApplication.instance() or QApplication([])


class _SettingsManager:
    def __init__(self):
        self.updated_payloads = []

    def update_settings(self, payload):
        self.updated_payloads.append(payload)
        return True


def test_yandex_save_rejects_entered_secret_when_secret_backend_is_unavailable(
    monkeypatch,
):
    monkeypatch.setattr(yandex_tab_module, "_SECRETS_AVAILABLE", False)
    tab = yandex_tab_module.YandexSettingsTab()
    manager = _SettingsManager()
    try:
        tab.use_backend_checkbox.setChecked(True)
        tab.user_token_edit.setText("user-token")

        with pytest.raises(SecretBackendError, match="YANDEX_SECRETS"):
            tab.save_specific_settings(manager)

        assert manager.updated_payloads == []
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_yandex_save_secrets_rejects_secure_backend_save_failure(monkeypatch):
    stored = []
    monkeypatch.setattr(yandex_tab_module, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        yandex_tab_module.secrets,
        "set",
        lambda name, value: stored.append((name, value)) or True,
    )
    monkeypatch.setattr(yandex_tab_module, "save_secrets", lambda: False)
    tab = yandex_tab_module.YandexSettingsTab()
    try:
        with pytest.raises(SecretBackendError, match="could not save"):
            tab._save_secrets({"api_key": "api-key"})

        assert stored == [("YANDEX_API_KEY", "api-key")]
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_yandex_blank_secret_field_preserves_existing_secret_and_explains_it(
    monkeypatch,
):
    stored = []
    monkeypatch.setattr(yandex_tab_module, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        yandex_tab_module.secrets,
        "set",
        lambda name, value: stored.append((name, value)) or True,
    )
    save_calls = []
    monkeypatch.setattr(
        yandex_tab_module,
        "save_secrets",
        lambda: save_calls.append(True) or True,
    )
    tab = yandex_tab_module.YandexSettingsTab()
    try:
        tab._save_secrets({"api_key": ""})

        assert stored == []
        assert save_calls == []
        assert "не удаляет" in tab.secret_persistence_hint_label.text()
    finally:
        tab.deleteLater()
        _APP.processEvents()
