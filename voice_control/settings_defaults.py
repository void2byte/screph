"""Pure voice_control settings defaults.

This module intentionally avoids settings_core and settings_modules imports so
voice_control can be reused outside Screph.
"""

from __future__ import annotations

import copy
from typing import Any


def get_voice_control_default_settings() -> dict[str, Any]:
    return copy.deepcopy(VOICE_CONTROL_DEFAULT_SETTINGS)


VOICE_CONTROL_DEFAULT_SETTINGS: dict[str, Any] = {
    "main": {"recognition_mode": 0},
    "voice_recognition": {
        "recognizer_type": "vosk",
        # The typed session runtime is the default Vosk production path.
        "model_size": "small",
        "chatgpt": {"mode": "streaming", "max_duration": 300},
        "openai": {
            "model": "whisper-1",
            "mode": "batch",
            "realtime_model": "gpt-live-transcribe",
            "realtime_delay": "high",
            "realtime_languages": ["ru"],
            "realtime_prompt": "",
            "realtime_keywords": [],
            "realtime_final_review": "suspicious",
            "realtime_final_model": "gpt-transcribe",
            "language": "auto",
            "use_separate_key": False,
            "voice_api_key_override": "",
            "provider_api_key": "",
            "api_base": "",
            "api_version": "",
            "custom_llm_provider": "",
            "max_retries": 0,
            "max_duration": 300,
        },
        "google": {
            "google_credentials_path": "",
            "language": "ru-RU",
            "model": "default",
            "sample_rate": 16000,
            "mode": "streaming",
            "use_backend": False,
            "max_duration": 300,
        },
        "yandex": {
            "api_key": "",
            "iam_token": "",
            "folder_id": "",
            "model": "general",
            "language": "ru-RU",
            "use_backend": False,
            "mode": "sdk",
            "auth_method": "api",
            "language_code": "ru-RU",
            "audio_format": "lpcm",
            "sample_rate_hertz": 16000,
            "max_duration": 300,
        },
        "vosk": {
            # Resolve this host-neutral value after host path composition.
            "model_path": "model/vosk-model-small-ru-0.22",
            "language": "ru",
            "sample_rate": 16000,
            "mode": "streaming",
            "punctuation_enabled": False,
            "punctuation_model_path": "",
            "max_duration": 300,
        },
        "backend": {
            "api_url": "http://127.0.0.1:8000/api/v1/inference/speech/",
        },
        "streaming": {
            "target_chunk_ms": 400,
            "single_utterance": False,
            "interim_results": True,
            "limit_enabled": True,
            "max_session_seconds": 300,
            "auto_reload_enabled": True,
            "soft_session_seconds": 290,
        },
    },
    "voice_annotation": {
        "auto_recognition": True,
        "audio_quality": "medium",
    },
    "ui_behavior": {
        "auto_hide_on_focus_loss": True,
        "focus_loss_scope": "screen_selector_only",
    },
}
