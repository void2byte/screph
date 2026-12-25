import pytest

from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
    OpenAIRecognizerSettingsViewModel,
)


class _Settings:
    def __init__(self, payload=None):
        self.payload = payload or {}
        self.updates = []

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        current = self.payload
        for part in str(key).split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    def update_settings(self, update):
        self.updates.append(update)
        return True


def test_openai_model_does_not_load_hidden_provider_key():
    settings = _Settings(
        {
            "voice_recognition": {
                "openai": {
                    "model": "whisper-1",
                    "use_separate_key": True,
                }
            }
        }
    )

    view_model = OpenAIRecognizerSettingsViewModel.load(
        settings,
        load_display_key=lambda _use_separate_key: "voice-secret",
        load_provider_key=lambda _model, _provider: "stale-provider-secret",
    )

    assert view_model.voice_api_key_override == "voice-secret"
    assert view_model.provider_api_key == ""


def test_openai_model_does_not_save_hidden_provider_key():
    settings = _Settings()
    saved_voice_keys = []
    saved_provider_keys = []
    view_model = OpenAIRecognizerSettingsViewModel(
        model="whisper-1",
        use_separate_key=True,
        voice_api_key_override="fresh-voice-secret",
        provider_api_key="stale-provider-secret",
    )

    view_model.persist(
        settings,
        save_override_key=saved_voice_keys.append,
        save_provider_key=lambda *args: saved_provider_keys.append(args),
    )

    assert saved_voice_keys == ["fresh-voice-secret"]
    assert saved_provider_keys == []


def test_non_openai_model_still_saves_provider_key():
    settings = _Settings()
    saved_provider_keys = []
    view_model = OpenAIRecognizerSettingsViewModel(
        model="groq/whisper-large-v3",
        provider_api_key="provider-secret",
    )

    view_model.persist(
        settings,
        save_provider_key=lambda *args: saved_provider_keys.append(args),
        validate=False,
    )

    assert saved_provider_keys == [
        ("groq/whisper-large-v3", "", "provider-secret")
    ]


def test_openai_model_reports_declined_settings_save():
    settings = _Settings()
    settings.update_settings = lambda _payload: False

    with pytest.raises(RuntimeError, match="OpenAI"):
        OpenAIRecognizerSettingsViewModel(model="whisper-1").persist(settings)
