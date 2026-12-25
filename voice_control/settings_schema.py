"""Schema provider for voice recognition and voice annotation settings."""

from __future__ import annotations

from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from voice_control.settings_defaults import get_voice_control_default_settings


VOICE_USER_DEFAULTS: dict[str, Any] = get_voice_control_default_settings()


_CHOICES: dict[str, tuple[Any, ...]] = {
    "main.recognition_mode": (0, 1, 2),
    "voice_recognition.recognizer_type": ("vosk", "yandex", "google", "openai", "chatgpt"),
    "voice_recognition.chatgpt.mode": ("streaming",),
    "voice_recognition.openai.mode": ("batch", "streaming"),
    "voice_recognition.openai.realtime_delay": (
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
    ),
    "voice_recognition.openai.realtime_final_review": (
        "off",
        "suspicious",
        "always",
    ),
    "voice_recognition.google.mode": ("sdk", "streaming", "async"),
    "voice_recognition.yandex.mode": ("sdk", "streaming", "async"),
    "voice_recognition.yandex.auth_method": ("api", "iam"),
    "voice_recognition.yandex.audio_format": ("lpcm", "oggopus"),
    "voice_recognition.vosk.mode": ("batch", "streaming"),
    "voice_annotation.audio_quality": ("low", "medium", "high"),
    "ui_behavior.focus_loss_scope": ("screen_selector_only", "any"),
}


def _minimum(minimum: int):
    def _validate(value: int) -> bool:
        return int(value) >= minimum

    return _validate


def _between(minimum: int, maximum: int):
    def _validate(value: int) -> bool:
        numeric = int(value)
        return minimum <= numeric <= maximum

    return _validate


_VALIDATORS = {
    "voice_recognition.chatgpt.max_duration": _between(1, 3600),
    "voice_recognition.openai.max_duration": _minimum(1),
    "voice_recognition.google.sample_rate": _minimum(1),
    "voice_recognition.google.max_duration": _minimum(1),
    "voice_recognition.yandex.sample_rate_hertz": _minimum(0),
    "voice_recognition.yandex.max_duration": _minimum(1),
    "voice_recognition.vosk.sample_rate": _minimum(1),
    "voice_recognition.vosk.max_duration": _minimum(1),
    "voice_recognition.streaming.target_chunk_ms": _between(100, 1000),
    "voice_recognition.streaming.max_session_seconds": _minimum(1),
    "voice_recognition.streaming.soft_session_seconds": _minimum(1),
}


_IGNORE_MISSING_KEYS = {
    "voice_recognition.openai.provider_api_key",
    "voice_recognition.openai.api_base",
    "voice_recognition.openai.api_version",
    "voice_recognition.openai.custom_llm_provider",
    "voice_recognition.openai.max_retries",
}


_REDACTED_KEYS = {
    "voice_recognition.openai.voice_api_key_override",
    "voice_recognition.openai.provider_api_key",
    "voice_recognition.yandex.api_key",
    "voice_recognition.yandex.iam_token",
}


def iter_voice_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(VOICE_USER_DEFAULTS):
        specs.append(_spec(key, default))
    return tuple(specs)


def get_voice_provider() -> SettingsProvider:
    return SettingsProvider(owner="voice_control", specs=iter_voice_specs())


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="voice_control",
        fallback_policy=(
            FallbackPolicy.IGNORE_MISSING
            if key in _IGNORE_MISSING_KEYS
            else FallbackPolicy.REPORT_AND_DEFAULT
        ),
        redact=key in _REDACTED_KEYS,
        description=f"Voice control setting {key}.",
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield dotted, value
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
