"""Voice annotation namespace applicator."""

from typing import TypedDict

from .settings_access import load_applicator_setting


class VoiceAnnotationSettingsPayload(TypedDict):
    max_duration: int
    auto_recognition: bool
    audio_quality: str


class VoiceSettingsApplicator:
    def __init__(self, settings_manager):
        self.settings_manager = settings_manager

    def _get(self, key: str, default, expected_type=None):
        return load_applicator_setting(
            self.settings_manager,
            key,
            default,
            expected_type=expected_type,
            context="VoiceSettingsApplicator",
        )

    def payload(self) -> VoiceAnnotationSettingsPayload:
        recognizer_type = self._get(
            "voice_recognition.recognizer_type",
            "vosk",
            str,
        )
        provider_key = (
            f"voice_recognition.{recognizer_type}.max_duration"
            if recognizer_type in {"vosk", "yandex", "google", "openai", "chatgpt"}
            else None
        )
        max_duration = self._get(provider_key, 300, int) if provider_key else 300
        return {
            "max_duration": max_duration,
            "auto_recognition": self._get(
                "voice_annotation.auto_recognition",
                True,
                bool,
            ),
            "audio_quality": self._get(
                "voice_annotation.audio_quality",
                "medium",
                str,
            ),
        }
