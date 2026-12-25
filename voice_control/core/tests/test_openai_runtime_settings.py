from voice_control.runtime_settings import OpenAIRecognizerRuntimeSettings


class _Settings:
    def __init__(self, payload):
        self.payload = payload

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        current = self.payload
        for part in str(key).split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current


def test_openai_runtime_settings_passes_resolved_voice_key(monkeypatch):
    settings = _Settings(
        {
            "voice_recognition": {
                "openai": {
                    "model": "whisper-1",
                    "language": "auto",
                    "use_separate_key": True,
                }
            }
        }
    )

    monkeypatch.setattr(
        "voice_control.utils.openai_speech.resolve_openai_voice_api_key",
        lambda **_kwargs: type(
            "Resolution",
            (),
            {"api_key": "voice-secret", "source": "voice_override"},
        )(),
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.resolve_litellm_provider_api_key",
        lambda **_kwargs: type(
            "Resolution",
            (),
            {"api_key": "", "source": "missing", "provider_id": "openai"},
        )(),
    )

    config = OpenAIRecognizerRuntimeSettings.load(settings).to_loader_config()

    assert config["voice_api_key_override"] == "voice-secret"
    assert config["use_separate_key"] is True


def test_openai_runtime_settings_does_not_use_provider_key_for_openai_model(
    monkeypatch,
):
    settings = _Settings(
        {
            "voice_recognition": {
                "openai": {
                    "model": "whisper-1",
                    "provider_api_key": "stale-provider-secret",
                    "use_separate_key": True,
                }
            }
        }
    )

    monkeypatch.setattr(
        "voice_control.utils.openai_speech.resolve_openai_voice_api_key",
        lambda **_kwargs: type(
            "Resolution",
            (),
            {"api_key": "voice-secret", "source": "voice_override"},
        )(),
    )

    def fail_provider_resolution(**_kwargs):
        raise AssertionError("OpenAI speech model must not resolve provider_api_key")

    monkeypatch.setattr(
        "voice_control.utils.openai_speech.resolve_litellm_provider_api_key",
        fail_provider_resolution,
    )

    config = OpenAIRecognizerRuntimeSettings.load(settings).to_loader_config()

    assert config["voice_api_key_override"] == "voice-secret"
    assert config["provider_api_key"] == ""
