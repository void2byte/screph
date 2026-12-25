from types import SimpleNamespace

import pytest

from PySide6.QtWidgets import QApplication

from voice_control.session.adapters.openai import OPENAI_BATCH_MODEL_CATALOG
from voice_control.ui.settings_tab import SettingsTabRecognizer
from voice_control.ui.settings_tabs.openai_settings_tab import OpenAISettingsTab
import voice_control.ui.settings_tabs.openai_settings_tab as openai_settings_tab


_APP = QApplication.instance() or QApplication([])


class _FakeSettingsManager:
    def __init__(self, values=None):
        self._values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self._values.get(key, default)


def _combo_data(combo):
    return [combo.itemData(i) for i in range(combo.count())]


def _combo_text(combo):
    return [combo.itemText(i) for i in range(combo.count())]


def test_openai_settings_tab_keeps_supported_catalog_before_server_check():
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "gpt-4o-transcribe",
                "language": "ru",
                "use_separate_key": False,
            }
        }
    )

    tab.load_specific_settings(settings)
    assert _combo_data(tab.model_combo) == [
        "auto",
        *OPENAI_BATCH_MODEL_CATALOG,
    ]
    assert tab.model_combo.isEditable() is True
    assert tab.get_settings()["model"] == "gpt-4o-transcribe"

    tab._apply_visible_models(["whisper-1", "gpt-4o-transcribe"])

    assert _combo_data(tab.model_combo) == [
        "auto",
        *OPENAI_BATCH_MODEL_CATALOG,
    ]
    assert tab.model_combo.currentData() == "gpt-4o-transcribe"


def test_openai_settings_tab_keeps_supported_catalog_when_api_lists_only_whisper():
    tab = OpenAISettingsTab()

    tab._apply_visible_models(["whisper-1"])

    model_ids = set(_combo_data(tab.model_combo))
    assert {
        "gpt-transcribe",
        "gpt-4o-transcribe",
        "gpt-4o-mini-transcribe",
        "whisper-1",
    }.issubset(model_ids)


def test_openai_settings_tab_exposes_realtime_transcription_models():
    tab = OpenAISettingsTab()
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("streaming"))

    assert _combo_data(tab.realtime_model_combo) == [
        "gpt-live-transcribe",
        "gpt-transcribe",
    ]
    tab.realtime_model_combo.setCurrentIndex(
        tab.realtime_model_combo.findData("gpt-transcribe")
    )

    assert tab.get_settings()["realtime_model"] == "gpt-transcribe"
    assert tab.realtime_model_combo.isHidden() is False
    assert tab.realtime_delay_combo.isHidden() is True
    assert tab.model_combo.isHidden() is True


def test_openai_settings_tab_shows_only_settings_for_selected_mode():
    tab = OpenAISettingsTab()

    assert tab.model_combo.isHidden() is False
    assert tab.language_combo.isHidden() is False
    assert tab.realtime_model_combo.isHidden() is True
    assert tab.realtime_languages_edit.isHidden() is True
    assert tab.realtime_prompt_edit.isHidden() is True
    assert tab.realtime_keywords_edit.isHidden() is True
    assert tab.realtime_final_review_combo.isHidden() is True
    assert tab.realtime_final_model_combo.isHidden() is True

    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("streaming"))

    assert tab.model_combo.isHidden() is True
    assert tab.language_combo.isHidden() is True
    assert tab.realtime_model_combo.isHidden() is False
    assert tab.realtime_languages_edit.isHidden() is False
    assert tab.realtime_prompt_edit.isHidden() is False
    assert tab.realtime_keywords_edit.isHidden() is False
    assert tab.realtime_final_review_combo.isHidden() is False

    tab.realtime_final_review_combo.setCurrentIndex(
        tab.realtime_final_review_combo.findData("suspicious")
    )

    assert tab.realtime_final_model_combo.isHidden() is False

    tab.realtime_final_review_combo.setCurrentIndex(
        tab.realtime_final_review_combo.findData("off")
    )

    assert tab.realtime_final_model_combo.isHidden() is True


def test_openai_settings_tab_round_trips_realtime_quality_settings():
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "mode": "streaming",
                "realtime_languages": ["ru", "en"],
                "realtime_prompt": "Техническая диктовка.",
                "realtime_keywords": ["Screph", "OpenAI"],
                "realtime_delay": "xhigh",
                "realtime_final_review": "always",
                "realtime_final_model": "gpt-4o-transcribe",
            }
        }
    )

    tab.load_specific_settings(settings)

    result = tab.get_settings()
    assert result["realtime_languages"] == ["ru", "en"]
    assert result["realtime_prompt"] == "Техническая диктовка."
    assert result["realtime_keywords"] == ["Screph", "OpenAI"]
    assert result["realtime_delay"] == "xhigh"
    assert result["realtime_final_review"] == "always"
    assert result["realtime_final_model"] == "gpt-4o-transcribe"


def test_openai_settings_tab_replaces_stale_realtime_conversation_model():
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "mode": "streaming",
                "realtime_model": "gpt-realtime-2.1",
            }
        }
    )

    tab.load_specific_settings(settings)

    assert _combo_data(tab.realtime_model_combo) == [
        "gpt-live-transcribe",
        "gpt-transcribe",
    ]
    assert tab.realtime_model_combo.currentData() == "gpt-live-transcribe"


def test_openai_settings_tab_keeps_catalog_when_model_check_fails():
    tab = OpenAISettingsTab()
    tab._preferred_model_id = "gpt-4o-transcribe"

    tab._on_access_checked(
        False,
        "OpenAI model list is unavailable for this key.",
        [],
        "llm_openai_profile",
    )

    assert _combo_data(tab.model_combo) == [
        "auto",
        *OPENAI_BATCH_MODEL_CATALOG,
    ]
    assert tab.visible_models_label.text() == "OpenAI model list is unavailable for this key."
    assert tab.get_settings()["model"] == "gpt-4o-transcribe"


def test_openai_settings_tab_check_result_does_not_show_dialog(monkeypatch):
    tab = OpenAISettingsTab()
    calls = []

    monkeypatch.setattr(
        'ui_common.notifications.information',
        lambda *args, **kwargs: calls.append("info"),
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *args, **kwargs: calls.append("warning"),
    )

    tab._show_feedback_after_refresh = True
    tab._on_access_checked(
        True,
        "OpenAI Speech is available.",
        ["whisper-1"],
        "llm_openai_profile",
    )

    assert calls == ["info"]
    assert "whisper-1" in tab.visible_models_label.text()
    assert "каталог" in tab.visible_models_label.text()


def test_openai_settings_tab_litellm_check_result_shows_structured_status(monkeypatch):
    tab = OpenAISettingsTab()
    calls = []

    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *args, **kwargs: calls.append("warning"),
    )

    tab._show_feedback_after_refresh = True
    tab._on_litellm_access_checked(
        False,
        "Invalid API key",
        "auth",
        "groq",
        "provider_override",
    )

    assert calls == ["warning"]
    assert "Статус: auth" in tab.visible_models_label.text()
    assert "Invalid API key" in tab.visible_models_label.text()


def test_openai_settings_tab_loads_llm_profile_key_when_no_override(monkeypatch):
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "whisper-1",
                "language": "ru",
                "use_separate_key": False,
            }
        }
    )

    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab._SECRETS_AVAILABLE",
        True,
    )
    fake_get_secret = lambda key, default="": {
        "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "llm-profile-key",  # pragma: allowlist secret
        "VOICE_OPENAI_API_KEY": "voice-openai-key",  # pragma: allowlist secret
    }.get(key, default)
    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab.get_secret",
        fake_get_secret,
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        fake_get_secret,
    )

    tab.load_specific_settings(settings)
    tab._update_key_source_status()

    assert tab.use_separate_key_checkbox.isChecked() is False
    assert tab.voice_key_edit.text() == "llm-profile-key"
    assert tab.key_source_status_label.text() == tab.tr(
        "Будет использоваться профиль подключения OpenAI из раздела "
        "«Подключения к моделям»."
    )


def test_openai_settings_tab_uses_llm_profile_key(monkeypatch):
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "whisper-1",
                "language": "ru",
                "use_separate_key": False,
            }
        }
    )

    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab._SECRETS_AVAILABLE",
        True,
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        lambda key, default="": {
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "fresh-llm-profile-key",  # pragma: allowlist secret
        }.get(key, default),
    )

    tab.load_specific_settings(settings)
    tab._update_key_source_status()

    assert tab.use_separate_key_checkbox.isChecked() is False
    assert tab.voice_key_edit.text() == "fresh-llm-profile-key"
    assert tab.key_source_status_label.text() == tab.tr(
        "Будет использоваться профиль подключения OpenAI из раздела "
        "«Подключения к моделям»."
    )


def test_openai_settings_tab_refreshes_llm_profile_key_display(monkeypatch):
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "whisper-1",
                "language": "ru",
                "use_separate_key": False,
            }
        }
    )
    secrets = {
        "LLM_PROFILE_OPENAI_DIRECT_API_KEY": "old-llm-profile-key",  # pragma: allowlist secret
    }

    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab._SECRETS_AVAILABLE",
        True,
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        lambda key, default="": secrets.get(key, default),
    )

    tab.load_specific_settings(settings)
    assert tab.voice_key_edit.text() == "old-llm-profile-key"

    secrets["LLM_PROFILE_OPENAI_DIRECT_API_KEY"] = "new-llm-profile-key"
    tab._update_key_source_status()

    assert tab.voice_key_edit.text() == "new-llm-profile-key"


def test_openai_settings_tab_allows_manual_litellm_model_without_openai_key(monkeypatch):
    tab = OpenAISettingsTab()
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        lambda key, default="": {
            "VOICE_DEEPGRAM_API_KEY": "deepgram-key",
        }.get(key, default),
    )

    tab.model_combo.setEditText("deepgram/nova-2")
    tab._on_model_changed()

    assert tab.get_settings()["model"] == "deepgram/nova-2"
    assert tab.check_access_button.isEnabled() is True
    assert tab.is_valid() is True
    assert "VOICE_DEEPGRAM_API_KEY" in tab.key_source_status_label.text()


def test_openai_settings_tab_loads_non_openai_provider_fields(monkeypatch):
    tab = OpenAISettingsTab()
    settings = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "groq/whisper-large-v3",
                "language": "ru",
                "use_separate_key": False,
                "api_base": "https://speech.example/v1",
                "api_version": "2025-01-01",
                "custom_llm_provider": "groq",
                "max_retries": 4,
            }
        }
    )

    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab._SECRETS_AVAILABLE",
        True,
    )
    monkeypatch.setattr(
        "voice_control.ui.settings_tabs.openai_settings_tab.get_secret",
        lambda key, default="": {
            "VOICE_GROQ_API_KEY": "groq-provider-key",
        }.get(key, default),
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        lambda key, default="": {
            "VOICE_GROQ_API_KEY": "groq-provider-key",
        }.get(key, default),
    )

    tab.load_specific_settings(settings)

    assert tab.get_settings()["model"] == "groq/whisper-large-v3"
    assert tab.provider_key_edit.text() == "groq-provider-key"
    assert tab.custom_provider_edit.text() == "groq"
    assert tab.api_base_edit.text() == "https://speech.example/v1"
    assert tab.api_version_edit.text() == "2025-01-01"
    assert tab.max_retries_spin.value() == 4
    assert tab.provider_name_value.text() == "Groq"
    assert "provider_api_key" in tab.key_source_status_label.text()


def test_openai_settings_tab_applies_provider_preset_metadata():
    tab = OpenAISettingsTab()

    tab.model_combo.setEditText("groq/whisper-large-v3")
    tab._on_model_changed()

    assert tab.custom_provider_edit.text() == "groq"
    assert tab.api_base_edit.text() == "https://api.groq.com/openai/v1"
    assert "VOICE_GROQ_API_KEY" in tab.provider_env_value.text()
    assert "Поставщик распознавания речи: groq" in tab.effective_config_value.text()
    assert "Модель распознавания речи: groq/whisper-large-v3" in tab.effective_config_value.text()
    assert "API base: https://api.groq.com/openai/v1" in tab.effective_config_value.text()
    assert tab.available_models_title.text() == "Статус проверки подключения:"


def test_openai_settings_tab_empty_voice_key_deletes_stale_secret(monkeypatch):
    deleted = []

    monkeypatch.setattr(openai_settings_tab, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        openai_settings_tab,
        "delete_secret",
        lambda key: deleted.append(key) or True,
    )

    with pytest.raises(RuntimeError, match="stale voice secret"):
        OpenAISettingsTab._save_voice_override_key(object(), "")

    assert deleted == ["VOICE_OPENAI_API_KEY"]


def test_openai_settings_tab_saves_non_empty_voice_key(monkeypatch):
    calls = []

    monkeypatch.setattr(openai_settings_tab, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        openai_settings_tab,
        "set_secret",
        lambda *args: calls.append(args) or True,
    )
    monkeypatch.setattr(
        openai_settings_tab,
        "get_secret",
        lambda _key, _default="": "sk-test",
    )

    OpenAISettingsTab._save_voice_override_key(object(), " sk-test ")

    assert calls == [("VOICE_OPENAI_API_KEY", "sk-test")]


def test_openai_settings_tab_empty_provider_key_keeps_existing_secret(monkeypatch):
    calls = []

    monkeypatch.setattr(openai_settings_tab, "_SECRETS_AVAILABLE", True)
    monkeypatch.setattr(
        openai_settings_tab,
        "resolve_litellm_provider_api_key",
        lambda **kwargs: SimpleNamespace(secret_name="VOICE_GROQ_API_KEY"),
    )
    monkeypatch.setattr(
        openai_settings_tab,
        "set_secret",
        lambda *args: calls.append(args),
    )

    OpenAISettingsTab._save_provider_key(object(), "groq/whisper-large-v3", "", "")

    assert calls == []


def test_settings_tab_live_apply_tracks_password_field_changes():
    tab = OpenAISettingsTab()
    tab.use_separate_key_checkbox.setChecked(True)
    calls = []
    host = SimpleNamespace(
        settings_widgets={"openai": tab},
        recognizer_type_combo=SimpleNamespace(currentData=lambda: "openai"),
        _loading_settings=False,
        _schedule_live_apply=lambda recognizer_type="": calls.append(
            recognizer_type
        ),
        apply_hint_label=SimpleNamespace(setText=lambda text: None),
        _live_signals_connected=False,
        _live_connected_widgets=set(),
        tr=lambda text: text,
    )

    SettingsTabRecognizer._connect_widget_live_settings_signals(
        host,
        "openai",
        tab,
    )

    tab.voice_key_edit.setText("partial-key")
    assert calls == ["openai"]


def test_openai_settings_tab_does_not_embed_usage_panel():
    tab = OpenAISettingsTab()
    assert not hasattr(tab, "usage_group")
    assert not hasattr(tab, "usage_summary_value")
    assert not hasattr(tab, "reset_usage_button")


def test_openai_settings_tab_copies_debug_example_to_clipboard(monkeypatch):
    tab = OpenAISettingsTab()
    calls = []

    monkeypatch.setattr(
        'ui_common.notifications.information',
        lambda *args, **kwargs: calls.append("info"),
    )

    tab.model_combo.setEditText("groq/whisper-large-v3")
    tab.custom_provider_edit.setText("groq")
    tab.provider_key_edit.setText("real-secret")
    tab.api_base_edit.setText("https://api.groq.com/openai/v1")
    tab._on_model_changed()
    tab._copy_request_example()

    clipboard_text = QApplication.clipboard().text()
    assert calls == ["info"]
    assert "real-secret" not in clipboard_text
    assert "${VOICE_GROQ_API_KEY}" in clipboard_text
    assert "groq/whisper-large-v3" in clipboard_text


def test_settings_tab_recognizer_notifies_active_widget_on_open():
    calls = []
    holder = SimpleNamespace(
        settings_widgets={
            "openai": SimpleNamespace(refresh_on_open=lambda: calls.append("openai"))
        },
        recognizer_type_combo=SimpleNamespace(currentData=lambda: "openai"),
    )

    SettingsTabRecognizer._notify_settings_widget_activated(holder)

    assert calls == ["openai"]
