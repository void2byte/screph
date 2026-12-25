from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
    GoogleRecognizerSettingsViewModel,
    OpenAIRecognizerSettingsViewModel,
    VoskRecognizerSettingsViewModel,
    YandexRecognizerSettingsViewModel,
)


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.updated_payloads = []

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def update_settings(self, payload):
        self.updated_payloads.append(payload)
        return True


def test_openai_recognizer_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "voice_recognition.openai": {
                "model": "groq/whisper-large-v3",
                "language": "ru",
                "realtime_languages": ["ru", "en"],
                "realtime_prompt": "Техническая диктовка.",
                "realtime_keywords": ["Screph"],
                "realtime_final_review": "always",
                "realtime_final_model": "gpt-4o-transcribe",
                "use_separate_key": False,
                "api_base": "https://speech.example/v1",
                "api_version": "2025-01-01",
                "custom_llm_provider": "groq",
                "max_retries": 3,
            },
            "voice_recognition.openai.max_duration": 123,
        }
    )
    saved_keys = []
    saved_provider_keys = []

    view_model = OpenAIRecognizerSettingsViewModel.load(
        manager,
        load_display_key=lambda use_separate_key: (
            "voice-key" if use_separate_key else ""
        ),
        load_provider_key=lambda model, provider: (
            "provider-key"
            if model == "groq/whisper-large-v3" and provider == "groq"
            else ""
        ),
    )

    assert view_model.model == "groq/whisper-large-v3"
    assert view_model.language == "ru"
    assert view_model.realtime_languages == ("ru", "en")
    assert view_model.realtime_prompt == "Техническая диктовка."
    assert view_model.realtime_keywords == ("Screph",)
    assert view_model.realtime_final_review == "always"
    assert view_model.realtime_final_model == "gpt-4o-transcribe"
    assert view_model.use_separate_key is False
    assert view_model.voice_api_key_override == ""
    assert view_model.provider_api_key == "provider-key"
    assert view_model.api_base == "https://speech.example/v1"
    assert view_model.api_version == "2025-01-01"
    assert view_model.custom_llm_provider == "groq"
    assert view_model.max_retries == 3
    assert view_model.max_duration == 123

    updated = OpenAIRecognizerSettingsViewModel(
        model="deepgram/whisper-large",
        language="de",
        realtime_languages=("de", "en"),
        realtime_prompt="Interview.",
        realtime_keywords=("Screph",),
        realtime_final_review="off",
        realtime_final_model="gpt-4o-mini-transcribe",
        use_separate_key=True,
        voice_api_key_override="new-key",
        provider_api_key="provider-new-key",
        api_base="https://proxy.example/v1",
        api_version="2024-12-01",
        custom_llm_provider="deepgram",
        max_retries=2,
        max_duration=222,
    )
    updated.persist(
        manager,
        save_override_key=lambda value: saved_keys.append(value),
        save_provider_key=lambda model, provider, value: saved_provider_keys.append(
            (model, provider, value)
        ),
    )

    assert saved_keys == ["new-key"]
    assert saved_provider_keys == [
        ("deepgram/whisper-large", "deepgram", "provider-new-key")
    ]
    assert manager.updated_payloads == [
        {
            "voice_recognition": {
                "openai": {
                    "model": "deepgram/whisper-large",
                    "mode": "batch",
                    "realtime_model": "gpt-live-transcribe",
                    "realtime_delay": "high",
                    "realtime_languages": ["de", "en"],
                    "realtime_prompt": "Interview.",
                    "realtime_keywords": ["Screph"],
                    "realtime_final_review": "off",
                    "realtime_final_model": "gpt-4o-mini-transcribe",
                    "language": "de",
                    "use_separate_key": True,
                    "api_base": "https://proxy.example/v1",
                    "api_version": "2024-12-01",
                    "custom_llm_provider": "deepgram",
                    "max_retries": 2,
                    "max_duration": 222,
                }
            }
        }
    ]
    assert updated.to_runtime_settings_dict()["voice_api_key_override"] == "new-key"
    assert updated.to_runtime_settings_dict()["provider_api_key"] == "provider-new-key"


def test_openai_recognizer_settings_view_model_rejects_invalid_litellm_settings():
    manager = _FakeSettingsManager()
    updated = OpenAIRecognizerSettingsViewModel(
        model="azure/whisper-1",
        language="de",
        use_separate_key=False,
        provider_api_key="provider-new-key",
        api_base="https://example.openai.azure.com",
        api_version="",
        custom_llm_provider="azure",
        max_retries=2,
        max_duration=222,
    )

    try:
        updated.persist(manager)
    except ValueError as exc:
        assert "Azure" in str(exc)
    else:
        raise AssertionError("Expected ValueError for invalid Azure config")


def test_google_recognizer_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "voice_recognition.google.google_credentials_path": "C:/cred.json",
            "voice_recognition.google.language": "en-US",
            "voice_recognition.google.model": "video",
            "voice_recognition.google.sample_rate": 48000,
            "voice_recognition.google.mode": "async",
            "voice_recognition.google.use_backend": True,
            "voice_recognition.google.max_duration": 444,
            "voice_recognition.streaming": {
                "target_chunk_ms": 650,
                "single_utterance": True,
                "interim_results": False,
            },
        }
    )
    saved_tokens = []

    view_model = GoogleRecognizerSettingsViewModel.load(
        manager,
        load_user_token=lambda: "secret-user-token",
    )

    assert view_model.google_credentials_path == "C:/cred.json"
    assert view_model.language == "en-US"
    assert view_model.model == "video"
    assert view_model.sample_rate == 48000
    assert view_model.mode == "async"
    assert view_model.use_backend is True
    assert view_model.target_chunk_ms == 650
    assert view_model.single_utterance is True
    assert view_model.interim_results is False
    assert view_model.user_token == "secret-user-token"
    assert view_model.max_duration == 444

    updated = GoogleRecognizerSettingsViewModel(
        google_credentials_path="D:/alt.json",
        language="de-DE",
        model="latest_long",
        sample_rate=16000,
        mode="streaming",
        use_backend=False,
        target_chunk_ms=500,
        single_utterance=False,
        interim_results=True,
        user_token="new-token",
        max_duration=321,
    )
    updated.persist(
        manager,
        save_user_token=lambda value: saved_tokens.append(value),
    )

    assert saved_tokens == ["new-token"]
    assert manager.updated_payloads == [
        {
            "voice_recognition": {
                "google": {
                    "google_credentials_path": "D:/alt.json",
                    "language": "de-DE",
                    "model": "latest_long",
                    "sample_rate": 16000,
                    "mode": "streaming",
                    "use_backend": False,
                    "max_duration": 321,
                },
                "streaming": {
                    "target_chunk_ms": 500,
                    "single_utterance": False,
                    "interim_results": True,
                },
                "backend": {},
            }
        }
    ]
    assert updated.to_runtime_settings_dict()["mode"] == "streaming"


def test_yandex_recognizer_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "voice_recognition.yandex": {
                "mode": "async",
                "language_code": "en-US",
                "model": "general:rc",
                "audio_format": "oggopus",
                "sample_rate_hertz": 48000,
                "use_backend": True,
                "auth_method": "iam",
            },
            "voice_recognition.streaming": {
                "target_chunk_ms": 650,
                "limit_enabled": False,
                "max_session_seconds": 900,
                "auto_reload_enabled": False,
                "soft_session_seconds": 870,
            },
            "voice_recognition.backend": {
                "user_token": "plain-backend-token",
            },
            "voice_recognition.yandex.max_duration": 555,
        }
    )
    saved_secret_payloads = []

    view_model = YandexRecognizerSettingsViewModel.load(
        manager,
        load_secret=lambda name: {
            "api_key": "yandex-api",
            "iam_token": "yandex-iam",
            "folder_id": "folder-1",
            "user_token": "secret-user-token",
        }.get(name, ""),
    )

    assert view_model.mode == "async"
    assert view_model.api_key == "yandex-api"
    assert view_model.iam_token == "yandex-iam"
    assert view_model.folder_id == "folder-1"
    assert view_model.language_code == "en-US"
    assert view_model.model == "general:rc"
    assert view_model.audio_format == "oggopus"
    assert view_model.sample_rate_hertz == 48000
    assert view_model.use_backend is True
    assert view_model.auth_method == "iam"
    assert view_model.user_token == "secret-user-token"
    assert view_model.target_chunk_ms == 650
    assert view_model.limit_enabled is False
    assert view_model.max_session_seconds == 900
    assert view_model.auto_reload_enabled is False
    assert view_model.soft_session_seconds == 870
    assert view_model.max_duration == 555

    updated = YandexRecognizerSettingsViewModel(
        mode="streaming",
        api_key="updated-api",
        iam_token="updated-iam",
        folder_id="updated-folder",
        language_code="ru-RU",
        model="general",
        audio_format="lpcm",
        sample_rate_hertz=0,
        use_backend=False,
        auth_method="api",
        user_token="updated-user-token",
        target_chunk_ms=500,
        limit_enabled=True,
        max_session_seconds=300,
        auto_reload_enabled=True,
        soft_session_seconds=290,
        max_duration=333,
    )
    updated.persist(
        manager,
        save_secrets=lambda values: saved_secret_payloads.append(values),
    )

    assert saved_secret_payloads == [
        {
            "api_key": "updated-api",
            "iam_token": "updated-iam",
            "folder_id": "updated-folder",
            "user_token": "updated-user-token",
        }
    ]
    assert manager.updated_payloads == [
        {
            "voice_recognition": {
                "yandex": {
                    "mode": "streaming",
                    "language_code": "ru-RU",
                    "model": "general",
                    "audio_format": "lpcm",
                    "sample_rate_hertz": 0,
                    "use_backend": False,
                    "auth_method": "api",
                    "max_duration": 333,
                },
                "streaming": {
                    "target_chunk_ms": 500,
                    "limit_enabled": True,
                    "max_session_seconds": 300,
                    "auto_reload_enabled": True,
                    "soft_session_seconds": 290,
                },
                "backend": {},
            }
        }
    ]
    assert updated.to_runtime_settings_dict() == {
        "mode": "streaming",
        "api_key": "updated-api",
        "iam_token": "updated-iam",
        "folder_id": "updated-folder",
        "language_code": "ru-RU",
        "model": "general",
        "audio_format": "lpcm",
    }


def test_yandex_view_model_never_reads_plaintext_backend_token():
    manager = _FakeSettingsManager(
        {
            "voice_recognition.backend": {
                "user_token": "plain-backend-token",
            }
        }
    )

    view_model = YandexRecognizerSettingsViewModel.load(
        manager,
        load_secret=lambda _name: "",
    )

    assert view_model.user_token == ""


def test_vosk_recognizer_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "voice_recognition.vosk": {
                "model_path": "C:/models/vosk-small-ru",
                "language": "en",
                "sample_rate": 48000,
                "mode": "batch",
                "punctuation_enabled": True,
                "punctuation_model_path": "C:/models/punc-en",
            },
            "voice_recognition.vosk.max_duration": 777,
        }
    )

    view_model = VoskRecognizerSettingsViewModel.load(manager)

    assert view_model.model_path == "C:/models/vosk-small-ru"
    assert view_model.language == "en"
    assert view_model.sample_rate == 48000
    assert view_model.mode == "batch"
    assert view_model.punctuation_enabled is True
    assert view_model.punctuation_model_path == "C:/models/punc-en"
    assert view_model.max_duration == 777

    updated = VoskRecognizerSettingsViewModel(
        model_path="D:/models/vosk-large-ru",
        language="ru",
        sample_rate=16000,
        mode="streaming",
        punctuation_enabled=False,
        punctuation_model_path="",
        max_duration=222,
    )
    updated.persist(manager)

    assert manager.updated_payloads == [
        {
            "voice_recognition": {
                "vosk": {
                    "model_path": "D:/models/vosk-large-ru",
                    "language": "ru",
                    "sample_rate": 16000,
                    "mode": "streaming",
                    "punctuation_enabled": False,
                    "punctuation_model_path": "",
                    "max_duration": 222,
                }
            }
        }
    ]
    assert updated.to_runtime_settings_dict()["mode"] == "streaming"
