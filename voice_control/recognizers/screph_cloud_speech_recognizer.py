from __future__ import annotations

import io
import uuid
import wave
from collections.abc import Callable
from typing import Any

import requests

from utils.secret_types import SecretReadStatus
from utils.system_secret_reader import system_secret_reader

from .base_recognizer import BaseRecognizer
from screph_process.messages import translate


class ScrephCloudSpeechError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = str(code or "cloud_speech_error")
        self.retryable = bool(retryable)


class ScrephCloudSpeechRecognizer(BaseRecognizer):
    SCHEMA_VERSION = "screph-speech-inference.v1"

    def __init__(self, config: dict[str, Any]):
        config = dict(config or {})
        settings_manager = config.get("settings_manager")
        if settings_manager is None or not callable(
            getattr(settings_manager, "get_setting", None)
        ):
            raise ValueError(
                "Screph Cloud speech recognizer requires an injected settings manager"
            )
        self.settings_manager = settings_manager
        self.api_url = str(
            config.get("api_url")
            or settings_manager.get_setting(
                "voice_recognition.backend.api_url",
                "",
                expected_type=str,
            )
            or ""
        ).strip()
        if not self.api_url:
            raise ValueError("Screph Cloud speech API URL is not configured")
        self.language_code = str(config.get("language_code") or "ru-RU")
        self.model = str(config.get("model") or "general")
        self.audio_format_hint = str(config.get("audio_format_hint") or "lpcm")
        self.sample_rate_hertz = int(config.get("sample_rate_hertz") or 16000)
        self.timeout_seconds = float(config.get("timeout_seconds") or 30.0)
        transport_retries = config.get("transport_retries", 1)
        self.transport_retries = max(0, int(transport_retries))
        self._session = config.get("http_session") or requests.Session()
        self._request_id_factory: Callable[[], str] = config.get(
            "request_id_factory"
        ) or (lambda: str(uuid.uuid4()))
        self._secrets = config.get("secrets_manager") or system_secret_reader
        self._token_secret_key = str(
            config.get("token_secret_key") or "SCREPH_TOKENS_ACCESS_TOKEN"
        ).strip()
        if not self._token_secret_key:
            raise ValueError("Screph Cloud token secret key must not be empty")

    def recognize_file(self, file_path: str) -> list[dict[str, Any]]:
        with open(file_path, "rb") as audio_file:
            wav_data = audio_file.read()
        return self._recognize_wav(wav_data)

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        channels: int = 1,
        sample_width: int = 2,
    ) -> list[dict[str, Any]]:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(int(channels))
            wav_file.setsampwidth(int(sample_width))
            wav_file.setframerate(int(sample_rate))
            wav_file.writeframes(bytes(audio_data))
        return self._recognize_wav(buffer.getvalue(), sample_rate=int(sample_rate))

    def _recognize_wav(
        self,
        wav_data: bytes,
        *,
        sample_rate: int | None = None,
    ) -> list[dict[str, Any]]:
        token_result = self._secrets.read(self._token_secret_key)
        if token_result.status is SecretReadStatus.BACKEND_ERROR:
            raise ScrephCloudSpeechError(
                "secret_backend_error",
                "Secure token storage is unavailable.",
            )
        if token_result.status is SecretReadStatus.MISSING or not token_result.value:
            raise ScrephCloudSpeechError(
                "not_authenticated",
                "Screph Cloud account token is not configured.",
            )

        request_id = str(self._request_id_factory() or "").strip()
        if not request_id:
            raise RuntimeError("Screph Cloud request id factory returned an empty id")
        headers = {
            "Authorization": f"Token {token_result.value}",
            "Idempotency-Key": request_id,
            "X-Recognition-Language": self.language_code,
            "X-Recognition-Model": self.model,
            "X-Recognition-Format": self.audio_format_hint,
            "X-Recognition-Sample-Rate": str(
                int(sample_rate or self.sample_rate_hertz)
            ),
        }
        last_transport_error: Exception | None = None
        for attempt in range(self.transport_retries + 1):
            try:
                response = self._session.post(
                    self.api_url,
                    files={"audio": ("audio.wav", wav_data, "audio/wav")},
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_transport_error = exc
                if attempt < self.transport_retries:
                    continue
                raise ScrephCloudSpeechError(
                    "transport_failure",
                    f"Screph Cloud speech request failed: {exc}",
                    retryable=True,
                ) from exc

            payload = self._decode_payload(response)
            if response.status_code >= 500 and attempt < self.transport_retries:
                continue
            return self._parse_response(response.status_code, payload)

        raise ScrephCloudSpeechError(
            "transport_failure",
            f"Screph Cloud speech request failed: {last_transport_error}",
            retryable=True,
        )

    @classmethod
    def _decode_payload(cls, response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ScrephCloudSpeechError(
                "invalid_response",
                "Screph Cloud speech response is not valid JSON.",
            ) from exc
        if not isinstance(payload, dict):
            raise ScrephCloudSpeechError(
                "invalid_response",
                "Screph Cloud speech response must be a JSON object.",
            )
        if payload.get("schema_version") != cls.SCHEMA_VERSION:
            raise ScrephCloudSpeechError(
                "unsupported_schema",
                "Screph Cloud returned an unsupported speech schema.",
            )
        return payload

    @classmethod
    def _parse_response(
        cls,
        status_code: int,
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if int(status_code) == 200 and payload.get("status") == "succeeded":
            result = payload.get("result")
            alternatives = (
                result.get("alternatives") if isinstance(result, dict) else None
            )
            if not isinstance(alternatives, list) or not all(
                isinstance(item, dict) for item in alternatives
            ):
                raise ScrephCloudSpeechError(
                    "invalid_response",
                    "Screph Cloud speech result has no typed alternatives.",
                )
            return [dict(item) for item in alternatives]
        error = payload.get("error")
        if not isinstance(error, dict):
            raise ScrephCloudSpeechError(
                "invalid_response",
                "Screph Cloud speech failure has no typed error.",
            )
        raise ScrephCloudSpeechError(
            str(error.get("code") or "cloud_speech_error"),
            str(error.get("message") or "Screph Cloud speech request failed."),
            retryable=bool(error.get("retryable")),
        )

    @staticmethod
    def get_supported_languages() -> list[dict[str, str]]:
        return [
            {"code": "ru-RU", "name": translate("VoiceMessages", "Русский")},
            {"code": "en-US", "name": "English"},
        ]

    @staticmethod
    def get_available_models(language_code: str) -> list[dict[str, str]]:
        return [{"id": "general", "name": "General"}]

    @staticmethod
    def get_config_schema() -> dict[str, Any]:
        return {
            "type": "object",
            "required": ["settings_manager"],
            "properties": {
                "api_url": {"type": "string"},
                "language_code": {"type": "string"},
                "model": {"type": "string"},
                "sample_rate_hertz": {"type": "integer", "minimum": 1},
                "timeout_seconds": {"type": "number", "exclusiveMinimum": 0},
                "transport_retries": {"type": "integer", "minimum": 0},
            },
        }

    @staticmethod
    def get_audio_format_requirements() -> dict[str, Any]:
        return {
            "format": "wav",
            "sample_rate_hz": 16000,
            "channels": 1,
            "encoding": "pcm_s16le",
        }
