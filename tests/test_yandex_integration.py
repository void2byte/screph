"""Opt-in transport smoke for the internal SpeechKit recognizer.

Silence permits an empty result and does not qualify transcription accuracy or
the production voice-session lifecycle. Offline SDK contract tests live beside
the recognizer in voice_control/recognizers/tests/test_yandex_recognizer.py.
"""

import os

import pytest


@pytest.mark.skipif(
    "yandex" not in os.environ.get("SCREPH_VOICE_LIVE_TESTS", "").split(",")
    or not os.environ.get("YANDEX_API_KEY", "").strip(),
    reason="Live Yandex smoke requires yandex in SCREPH_VOICE_LIVE_TESTS and YANDEX_API_KEY",
)
def test_yandex_recognizer_integration_with_api_key():
    from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer

    recognizer = YandexSpeechRecognizer(
        {
            "api_key": os.environ["YANDEX_API_KEY"].strip(),
            "language_code": "ru-RU",
            "model": "general",
            "sample_rate_hertz": 16000,
            "audio_format_hint": "lpcm",
        }
    )
    results = recognizer.recognize_audio_data(
        b"\x00\x00" * 16000, sample_rate=16000, channels=1, sample_width=2
    )

    assert isinstance(results, list)
    for result in results:
        assert isinstance(result, dict)
        assert isinstance(result["text"], str)
        assert isinstance(result["confidence"], (int, float))
        assert isinstance(result["words"], list)
