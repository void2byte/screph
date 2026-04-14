"""OpenAI Speech recognizer for voice_control."""

from __future__ import annotations

import io
import logging
import os
import wave
from typing import Any, Dict, List, Union

import requests

from voice_control.recognizers.base_recognizer import BaseRecognizer
from voice_control.utils.openai_speech import (
    extract_openai_error_message,
    list_visible_openai_speech_models,
    normalize_openai_transcription_language,
    resolve_openai_speech_model,
    resolve_openai_voice_api_key,
)

logger = logging.getLogger(__name__)


class OpenAISpeechRecognizer(BaseRecognizer):
    """Speech recognizer backed by OpenAI audio transcription API."""

    def __init__(self, config: Dict[str, Any]):
        self.config = dict(config or {})
        super().__init__(self.config)

        self.language = normalize_openai_transcription_language(
            self.config.get("language", "auto")
        )
        self.requested_model = str(
            self.config.get("model", "whisper-1") or "whisper-1"
        ).strip()
        self.use_separate_key = bool(self.config.get("use_separate_key", False))
        self._override_key = str(
            self.config.get("voice_api_key_override", "") or ""
        ).strip()
        self.timeout_s = float(self.config.get("timeout_s", 60.0) or 60.0)

        key_resolution = resolve_openai_voice_api_key(
            use_separate_key=self.use_separate_key,
            override_key=self._override_key,
        )
        self.api_key = key_resolution.api_key
        self.api_key_source = key_resolution.source
        if not self.api_key:
            raise ValueError("OpenAI API key is not configured for voice recognition")

        visible_models, error_message = list_visible_openai_speech_models(self.api_key)
        if error_message:
            raise ValueError(error_message)

        self.visible_models = visible_models
        self.model = resolve_openai_speech_model(self.requested_model, visible_models)
        if not self.model:
            raise ValueError(
                f"Requested OpenAI speech model '{self.requested_model}' is not visible for this key"
            )

    @staticmethod
    def _build_runtime_error_message(
        response: requests.Response,
        detail: str,
    ) -> str:
        message = f"OpenAI speech request returned HTTP {response.status_code}."
        if detail:
            message = f"{message} {detail}"

        normalized_detail = str(detail or "").strip().lower()
        if response.status_code == 429 and any(
            token in normalized_detail
            for token in ("quota", "billing", "credit", "credits", "balance")
        ):
            message = (
                f"{message} OpenAI billing or quota appears to be exhausted."
            )
        return message

    def _transcribe_payload(
        self,
        *,
        file_name: str,
        file_bytes: bytes,
        content_type: str,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if not file_bytes:
            return []

        data = {"model": self.model}
        if self.language:
            data["language"] = self.language

        try:
            response = requests.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                data=data,
                files={"file": (file_name, file_bytes, content_type)},
                timeout=self.timeout_s,
            )
        except Exception as exc:
            logger.error("OpenAI speech request failed: %s", exc)
            raise RuntimeError(f"Failed to reach OpenAI API: {exc}") from exc

        if response.status_code != 200:
            detail = extract_openai_error_message(response)
            message = self._build_runtime_error_message(response, detail)
            logger.error(
                "%s",
                message,
            )
            raise RuntimeError(message)

        try:
            payload = response.json()
        except Exception as exc:
            logger.error("Failed to parse OpenAI speech response: %s", exc)
            raise RuntimeError(
                f"Failed to parse OpenAI speech response: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise RuntimeError("OpenAI speech response has unexpected format.")

        text = str(payload.get("text") or payload.get("transcript") or "").strip()
        if not text:
            return []

        return [{"text": text, "confidence": 1.0, "words": []}]

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            if not file_path or not os.path.exists(file_path):
                return []
            with open(file_path, "rb") as audio_file:
                file_bytes = audio_file.read()
            file_name = os.path.basename(file_path) or "audio.wav"
            content_type = (
                "audio/wav" if str(file_name).lower().endswith(".wav") else "application/octet-stream"
            )
            return self._transcribe_payload(
                file_name=file_name,
                file_bytes=file_bytes,
                content_type=content_type,
            )
        except Exception as exc:
            logger.error("OpenAI speech file recognition failed: %s", exc)
            raise

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int,
        channels: int,
        sample_width: int,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            if not audio_data:
                return []

            wav_buffer = io.BytesIO()
            with wave.open(wav_buffer, "wb") as wav_file:
                wav_file.setnchannels(int(channels or 1))
                wav_file.setsampwidth(int(sample_width or 2))
                wav_file.setframerate(int(sample_rate or 16000))
                wav_file.writeframes(audio_data)

            return self._transcribe_payload(
                file_name="audio.wav",
                file_bytes=wav_buffer.getvalue(),
                content_type="audio/wav",
            )
        except Exception as exc:
            logger.error("OpenAI speech in-memory recognition failed: %s", exc)
            raise

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        return [
            {"code": "auto", "name": "Auto"},
            {"code": "ru", "name": "Russian"},
            {"code": "en", "name": "English"},
            {"code": "de", "name": "German"},
            {"code": "fr", "name": "French"},
            {"code": "es", "name": "Spanish"},
        ]

    @staticmethod
    def get_available_models(language_code: str = "") -> List[Dict[str, str]]:
        del language_code
        return []

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "model": {"type": "string", "default": "whisper-1"},
                "language": {"type": "string", "default": "auto"},
                "use_separate_key": {"type": "boolean", "default": False},
            },
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        return {
            "format": "wav",
            "sample_rate_hz": 16000,
            "channels": 1,
            "encoding": "pcm_s16le",
        }
