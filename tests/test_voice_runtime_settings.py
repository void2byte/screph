import sys
from types import SimpleNamespace

from voice_control import runtime_paths
from voice_control.runtime_paths import configure_voice_runtime_paths
from voice_control.runtime_settings import (
    OpenAIRecognizerRuntimeSettings,
    VoiceAnnotationRuntimeSettings,
    VoiceRecognizerRuntimeState,
    VoiceStreamingRuntimeSettings,
    VoskRecognizerRuntimeSettings,
    YandexRecognizerRuntimeSettings,
)


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)


def test_voice_recognizer_runtime_state_preserves_enabled_cloud_selection():
    google_state = VoiceRecognizerRuntimeState.load(
        _FakeSettingsManager(
            {
                "voice_recognition.recognizer_type": "google",
                "voice_recognition.google": {
                    "mode": "streaming",
                    "use_backend": False,
                },
                "voice_recognition.streaming": {"target_chunk_ms": 550},
                "main.recognition_mode": 2,
            }
        )
    )

    assert google_state.recognizer_type == "google"
    assert google_state.is_streaming_selected() is True
    assert google_state.streaming_target_chunk_ms == 550
    assert google_state.recognition_commit_mode == 2

    yandex_backend_state = VoiceRecognizerRuntimeState.load(
        _FakeSettingsManager(
            {
                "voice_recognition.recognizer_type": "yandex",
                "voice_recognition.yandex": {
                    "mode": "streaming",
                    "use_backend": True,
                },
            }
        )
    )

    assert yandex_backend_state.recognizer_type == "yandex"
    assert yandex_backend_state.is_streaming_selected() is False
    assert yandex_backend_state.uses_backend() is True


def test_voice_annotation_runtime_settings_uses_qualified_recognizer_values():
    settings = VoiceAnnotationRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.recognizer_type": "openai",
                "voice_recognition.openai.max_duration": 777,
                "voice_recognition.vosk.max_duration": 456,
                "voice_annotation.auto_recognition": False,
                "voice_annotation.audio_quality": "high",
                "voice_recognition.model_size": "large",
                "voice_recognition.streaming": {"target_chunk_ms": 620},
                "main.recognition_mode": 1,
            }
        )
    )

    assert settings.recognizer_type == "openai"
    assert settings.max_duration_sec == 777
    assert settings.auto_recognition_enabled is False
    assert settings.audio_quality == "high"
    assert settings.vosk_model_size == "large"
    assert settings.streaming_target_chunk_ms == 620
    assert settings.recognition_commit_mode == 1


def test_openai_runtime_settings_keep_optional_litellm_fields():
    settings = OpenAIRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.openai": {
                    "model": "hosted_vllm/whisper-large-v3",
                    "language": "en",
                    "use_separate_key": False,
                    "provider_api_key": "inline-provider-key",
                    "api_base": "https://stt.example/v1",
                    "api_version": "2024-01-01",
                    "custom_llm_provider": "openai",
                    "max_retries": 2,
                }
            }
        )
    )

    assert settings.to_loader_config() == {
        "model": "hosted_vllm/whisper-large-v3",
        "mode": "batch",
        "realtime_model": "gpt-live-transcribe",
        "realtime_delay": "high",
        "realtime_languages": ["ru"],
        "realtime_prompt": "",
        "realtime_keywords": [],
        "realtime_final_review": "suspicious",
        "realtime_final_model": "gpt-transcribe",
        "language": "en",
        "use_separate_key": False,
        "provider_api_key": "inline-provider-key",
        "api_base": "https://stt.example/v1",
        "api_version": "2024-01-01",
        "custom_llm_provider": "openai",
        "max_retries": 2,
        "voice_api_key_override": "",
    }


def test_openai_runtime_settings_replace_unsupported_realtime_model():
    settings = OpenAIRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.openai": {
                    "mode": "streaming",
                    "realtime_model": "gpt-realtime-2.1",
                }
            }
        )
    )

    assert settings.realtime_model == "gpt-live-transcribe"


def test_openai_runtime_settings_resolve_provider_key_from_secret(monkeypatch):
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.get_secret",
        lambda key, default="": {
            "VOICE_GROQ_API_KEY": "groq-secret",
        }.get(key, default),
    )

    settings = OpenAIRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.openai": {
                    "model": "groq/whisper-large-v3",
                    "language": "en",
                    "use_separate_key": False,
                    "custom_llm_provider": "groq",
                    "max_retries": 1,
                }
            }
        )
    )

    assert settings.provider_api_key == "groq-secret"
    assert settings.to_loader_config()["provider_api_key"] == "groq-secret"


def test_voice_streaming_runtime_settings_loads_session_limits():
    settings = VoiceStreamingRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.streaming": {
                    "target_chunk_ms": 510,
                    "limit_enabled": False,
                    "max_session_seconds": 720,
                    "auto_reload_enabled": False,
                    "soft_session_seconds": 680,
                }
            }
        )
    )

    assert settings.target_chunk_ms == 510
    assert settings.limit_enabled is False
    assert settings.max_session_seconds == 720
    assert settings.auto_reload_enabled is False
    assert settings.soft_session_seconds == 680


def test_yandex_runtime_settings_loads_secret_backed_credentials(monkeypatch):
    fake_secrets = SimpleNamespace(
        secrets=SimpleNamespace(
            get=lambda key, default="": {
                "YANDEX_API_KEY": "",
                "YANDEX_IAM_TOKEN": "iam-secret",
                "YANDEX_FOLDER_ID": "folder-secret",
            }.get(key, default)
        )
    )
    monkeypatch.setitem(sys.modules, "utils.secrets_config", fake_secrets)

    settings = YandexRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.yandex": {
                    "mode": "async",
                    "use_backend": False,
                    "auth_method": "",
                    "language_code": "en-US",
                    "model": "general:rc",
                    "audio_format": "lpcm",
                    "sample_rate_hertz": 16000,
                }
            }
        )
    )

    assert settings.auth_method == "iam"
    assert settings.api_key == ""
    assert settings.iam_token == "iam-secret"
    assert settings.folder_id == "folder-secret"
    assert settings.has_required_local_credentials() is True
    assert settings.requires_folder_id() is False
    assert settings.to_loader_config("high") == {
        "api_key": "",
        "iam_token": "iam-secret",
        "folder_id": "folder-secret",
        "language_code": "en-US",
        "model": "general:rc",
        "audio_format_hint": "oggopus",
        "sample_rate_hertz": 48000,
    }


def test_yandex_runtime_settings_ignore_legacy_language_alias():
    settings = YandexRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.yandex": {
                    "language": "de-DE",
                }
            }
        )
    )

    assert settings.language_code == "ru-RU"


def test_vosk_runtime_settings_resolves_relative_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("VOICE_CONTROL_DATA_DIR", raising=False)
    monkeypatch.delenv("VOICE_CONTROL_MODEL_DIR", raising=False)
    monkeypatch.setattr(runtime_paths, "_host_path_adapter", None)
    configure_voice_runtime_paths(
        runtime_root=tmp_path,
        model_root=tmp_path / "model",
    )

    settings = VoskRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {
                "voice_recognition.vosk": {
                    "model_path": "model/vosk-model-small-ru-0.22",
                    "language": "ru",
                    "sample_rate": 16000,
                    "mode": "streaming",
                    "punctuation_enabled": True,
                    "punctuation_model_path": "model/vosk-recasepunc-ru-0.22",
                }
            }
        )
    )

    assert settings.mode == "streaming"
    assert settings.model_path == str(
        tmp_path / "model" / "vosk-model-small-ru-0.22"
    )
    assert settings.punctuation_model_path == str(
        tmp_path / "model" / "vosk-recasepunc-ru-0.22"
    )


def test_vosk_runtime_settings_bounds_corrupt_sample_rate():
    for value in (1, 10**12, "invalid"):
        settings = VoskRecognizerRuntimeSettings.load(
            _FakeSettingsManager(
                {"voice_recognition.vosk": {"sample_rate": value}}
            )
        )

        assert settings.sample_rate == 16_000

    settings = VoskRecognizerRuntimeSettings.load(
        _FakeSettingsManager(
            {"voice_recognition.vosk": {"sample_rate": 44_100}}
        )
    )

    assert settings.sample_rate == 44_100


def test_screph_voice_readiness_matches_process_and_selected_model(
    monkeypatch,
    tmp_path,
):
    from voice_control.screph_integration.session_runtime import (
        _apply_in_process_dependency_readiness,
        _apply_selected_vosk_model_readiness,
    )
    from voice_control.session import (
        VOSK_CAPABILITY_DESCRIPTORS,
        VoiceCapabilityReadiness,
    )

    missing_model = tmp_path / "missing-vosk-model"
    readiness = tuple(
        VoiceCapabilityReadiness(
            capability_id=descriptor.capability_id,
            available=True,
            code="ready",
        )
        for descriptor in VOSK_CAPABILITY_DESCRIPTORS
    )

    result = _apply_selected_vosk_model_readiness(
        readiness,
        settings_snapshot={
            "voice_recognition": {
                "vosk": {
                    "model_path": str(missing_model),
                    "mode": "streaming",
                }
            }
        },
    )

    assert {item.code for item in result} == {"model_asset_missing"}
    assert not any(item.available for item in result)

    incomplete_model = tmp_path / "incomplete-vosk-model"
    incomplete_model.mkdir()
    result = _apply_selected_vosk_model_readiness(
        readiness,
        settings_snapshot={
            "voice_recognition": {
                "vosk": {
                    "model_path": str(incomplete_model),
                    "mode": "streaming",
                }
            }
        },
    )

    assert {item.code for item in result} == {"model_asset_incomplete"}
    assert not any(item.available for item in result)

    monkeypatch.setattr(
        "voice_control.screph_integration.session_runtime.importlib.util.find_spec",
        lambda module_name: object() if module_name == "vosk" else None,
    )
    result = _apply_in_process_dependency_readiness(readiness)

    assert {item.code for item in result} == {
        "audio_capture_dependency_missing"
    }
    assert not any(item.available for item in result)


def test_screph_voice_runtime_caps_corrupt_recording_duration():
    from voice_control.screph_integration.session_runtime import (
        _read_positive_int,
    )

    settings = _FakeSettingsManager(
        {"voice_recognition.vosk.max_duration": 10**12}
    )

    assert (
        _read_positive_int(
            settings,
            "voice_recognition.vosk.max_duration",
            300,
        )
        == 3600
    )
