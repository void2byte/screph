from __future__ import annotations

from types import SimpleNamespace

import requests

from utils.secret_types import SecretReadResult
from voice_control.recognizer_loader.yandex_loader import (
    load_yandex_backend_recognizer,
)
from voice_control.recognizers.screph_cloud_speech_recognizer import (
    ScrephCloudSpeechError,
    ScrephCloudSpeechRecognizer,
)


class _Settings:
    def get_setting(self, key, default=None, **_kwargs):
        if key == "voice_recognition.backend.api_url":
            return "https://cloud.example/api/v1/inference/speech/"
        return default


class _Secrets:
    def __init__(self, result):
        self.result = result
        self.keys = []

    def read(self, key):
        self.keys.append(key)
        return self.result


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _success_payload(text="recognized"):
    return {
        "schema_version": "screph-speech-inference.v1",
        "request_id": "request-1",
        "status": "succeeded",
        "replayed": False,
        "result": {"text": text, "alternatives": [{"text": text}]},
        "usage": {"billing_units": 1, "billing_unit_seconds": 15},
        "billing": {"debited_units": 1},
    }


def test_cloud_speech_transport_retry_reuses_idempotency_key() -> None:
    calls = []

    class _Session:
        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if len(calls) == 1:
                raise requests.Timeout("lost response")
            return _Response(200, _success_payload())

    secrets = _Secrets(SecretReadResult.found("token"))
    recognizer = ScrephCloudSpeechRecognizer(
        {
            "settings_manager": _Settings(),
            "secrets_manager": secrets,
            "http_session": _Session(),
            "request_id_factory": lambda: "stable-request-id",
            "transport_retries": 1,
        }
    )

    result = recognizer.recognize_audio_data(b"\x00\x00" * 10)

    assert result == [{"text": "recognized"}]
    assert len(calls) == 2
    assert calls[0][1]["headers"]["Idempotency-Key"] == "stable-request-id"
    assert calls[1][1]["headers"]["Idempotency-Key"] == "stable-request-id"
    assert calls[0][1]["headers"]["Authorization"] == "Token token"
    assert secrets.keys == ["SCREPH_TOKENS_ACCESS_TOKEN"]


def test_cloud_speech_surfaces_typed_server_error() -> None:
    response = _Response(
        402,
        {
            "schema_version": "screph-speech-inference.v1",
            "request_id": "request-1",
            "status": "failed",
            "replayed": False,
            "error": {
                "code": "insufficient_balance",
                "message": "No balance",
                "retryable": False,
            },
        },
    )
    session = SimpleNamespace(post=lambda *_args, **_kwargs: response)
    recognizer = ScrephCloudSpeechRecognizer(
        {
            "settings_manager": _Settings(),
            "secrets_manager": _Secrets(SecretReadResult.found("token")),
            "http_session": session,
            "request_id_factory": lambda: "request-1",
            "transport_retries": 0,
        }
    )

    try:
        recognizer.recognize_audio_data(b"\x00\x00" * 10)
    except ScrephCloudSpeechError as exc:
        assert exc.code == "insufficient_balance"
        assert str(exc) == "No balance"
        assert exc.retryable is False
    else:
        raise AssertionError("Typed cloud speech error was not raised")


def test_cloud_speech_does_not_fallback_when_secret_backend_fails() -> None:
    recognizer = ScrephCloudSpeechRecognizer(
        {
            "settings_manager": _Settings(),
            "secrets_manager": _Secrets(
                SecretReadResult.backend_error("credential manager unavailable")
            ),
            "http_session": SimpleNamespace(
                post=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                    AssertionError("HTTP must not be called")
                )
            ),
        }
    )

    try:
        recognizer.recognize_audio_data(b"\x00\x00" * 10)
    except ScrephCloudSpeechError as exc:
        assert exc.code == "secret_backend_error"
    else:
        raise AssertionError("Secret backend failure was silently ignored")


def test_cloud_speech_zero_retries_sends_once_for_server_failure() -> None:
    calls = []
    response = _Response(
        502,
        {
            "schema_version": "screph-speech-inference.v1",
            "request_id": "request-1",
            "status": "failed",
            "error": {
                "code": "provider_failure",
                "message": "Provider failed",
                "retryable": True,
            },
        },
    )
    recognizer = ScrephCloudSpeechRecognizer(
        {
            "settings_manager": _Settings(),
            "secrets_manager": _Secrets(SecretReadResult.found("token")),
            "http_session": SimpleNamespace(
                post=lambda *_args, **_kwargs: calls.append(1) or response
            ),
            "transport_retries": 0,
        }
    )

    try:
        recognizer.recognize_audio_data(b"\x00\x00" * 10)
    except ScrephCloudSpeechError as exc:
        assert exc.code == "provider_failure"
        assert exc.retryable is True
    else:
        raise AssertionError("Typed provider failure was not raised")

    assert calls == [1]


def test_backend_loader_does_not_read_local_provider_credentials(monkeypatch) -> None:
    monkeypatch.setattr(
        "voice_control.recognizer_loader.yandex_loader."
        "YandexRecognizerRuntimeSettings.load",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Local Yandex credentials must not be read")
        ),
    )

    recognizer = load_yandex_backend_recognizer(_Settings())

    assert isinstance(recognizer, ScrephCloudSpeechRecognizer)
    assert recognizer.audio_format_hint == "lpcm"
