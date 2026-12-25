"""Offline SDK checks for the internal recognizer, separate from session lifecycle."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import pytest

from voice_control.recognizers import yandex_recognizer as module


@pytest.fixture
def sdk(monkeypatch, tmp_path):
    model = SimpleNamespace(transcribe_file=Mock(return_value=[]))
    credentials = Mock(return_value=object())
    configure = Mock()
    monkeypatch.setattr(module.creds, "YandexCredentials", credentials)
    monkeypatch.setattr(module, "configure_credentials", configure)
    monkeypatch.setattr(module.model_repository, "recognition_model", Mock(return_value=model))
    original_mkstemp = module.tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        return original_mkstemp(*args, **kwargs, dir=tmp_path)

    monkeypatch.setattr(module.tempfile, "mkstemp", mkstemp)
    return SimpleNamespace(model=model, credentials=credentials, configure=configure)


@pytest.mark.parametrize(
    ("credential_name", "language", "expected_language"),
    [("api_key", "en", "en-US"), ("iam_token", "ru", "ru-RU")],
)
def test_sdk_configuration_uses_request_credentials_and_model(
    sdk, credential_name, language, expected_language
):
    recognizer = module.YandexSpeechRecognizer(
        {
            credential_name: "offline-test-credential",  # pragma: allowlist secret
            "language_code": language,
            "model": "telephony",
            "sample_rate_hertz": 8000,
        }
    )

    sdk.credentials.assert_called_once_with(**{credential_name: "offline-test-credential"})
    sdk.configure.assert_called_once_with(yandex_credentials=sdk.credentials.return_value)
    assert sdk.model.model == "telephony"
    assert sdk.model.language == expected_language
    assert sdk.model.audio_processing_type == module.AudioProcessingType.Full
    assert recognizer.sample_rate == 8000
    assert recognizer.audio_format_hint == "lpcm"


@pytest.mark.parametrize("converted", [False, True], ids=["native-wav", "converted-wav"])
@pytest.mark.parametrize("provider_fails", [False, True], ids=["success", "provider-failure"])
def test_pcm_payload_result_and_temporary_cleanup(
    sdk, monkeypatch, tmp_path, converted, provider_fails
):
    recognizer = module.YandexSpeechRecognizer({"api_key": "offline-test-credential"})  # pragma: allowlist secret
    pcm = b"\x01\x00\x02\x00" * 40
    paths_seen = []

    if converted:
        def convert(source, target_sample_rate):
            assert target_sample_rate == 16000
            source_path = Path(source)
            paths_seen.append(source_path)
            converted_path = tmp_path / "converted.wav"
            converted_path.write_bytes(source_path.read_bytes())
            return str(converted_path)

        monkeypatch.setattr(recognizer, "_convert_audio_if_needed", convert)

    def transcribe(*, audio_path):
        path = Path(audio_path)
        paths_seen.append(path)
        with wave.open(str(path), "rb") as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getframerate() == 16000
            assert wav.readframes(wav.getnframes()) == pcm
        if provider_fails:
            raise RuntimeError("offline provider failure")
        return [
            SimpleNamespace(
                text="hello",
                confidence=0.98765,
                words=[SimpleNamespace(
                    text="hello", start_time_ms=10, end_time_ms=50, confidence=0.87654
                )],
            )
        ]

    sdk.model.transcribe_file.side_effect = transcribe
    if provider_fails:
        with pytest.raises(RuntimeError, match="offline provider failure"):
            recognizer.recognize_audio_data(pcm, sample_rate=16000, channels=1, sample_width=2)
    else:
        results = recognizer.recognize_audio_data(
            pcm, sample_rate=16000, channels=1, sample_width=2
        )
        assert results == [{
            "text": "hello",
            "confidence": 0.9877,
            "words": [{
                "text": "hello", "start_time_ms": 10, "end_time_ms": 50,
                "confidence": 0.8765,
            }],
        }]

    sdk.model.transcribe_file.assert_called_once()
    assert paths_seen
    assert all(not path.exists() for path in paths_seen)
    assert list(tmp_path.iterdir()) == []


def test_empty_pcm_is_rejected_without_sdk_call_or_temporary_files(sdk, tmp_path):
    recognizer = module.YandexSpeechRecognizer({"api_key": "offline-test-credential"})  # pragma: allowlist secret

    with pytest.raises(ValueError, match="Пустые аудиоданные"):
        recognizer.recognize_audio_data(b"")

    sdk.model.transcribe_file.assert_not_called()
    assert list(tmp_path.iterdir()) == []
