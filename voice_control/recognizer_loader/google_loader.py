"""Helpers for loading Google recognizers without leaking backend imports into UI."""

from __future__ import annotations

import logging
from typing import Any

from voice_control.recognizers.google_recognizer import GoogleSpeechRecognizer

try:
    from voice_control.recognizers.google_streaming_recognizer import (
        GoogleStreamingRecognizer,
    )
except Exception:
    GoogleStreamingRecognizer = None

try:
    from voice_control.recognizers.google_async_recognizer import (
        GoogleAsyncRecognizer,
    )
except Exception:
    GoogleAsyncRecognizer = None

try:
    from voice_control.recognizers.google_backend_recognizer import (
        GoogleBackendRecognizer,
    )
except Exception:
    GoogleBackendRecognizer = None


logger = logging.getLogger(__name__)


def _build_google_config(settings_manager: Any) -> dict[str, Any]:
    google_settings = settings_manager.get_setting("voice_recognition.google", {}) or {}
    return {
        "google_credentials_path": google_settings.get("google_credentials_path", ""),
        "language": google_settings.get("language", "ru-RU"),
        "model": google_settings.get("model", "default"),
        "sample_rate": int(google_settings.get("sample_rate", 16000) or 16000),
        "mode": google_settings.get("mode", "streaming"),
        "use_backend": bool(google_settings.get("use_backend", False)),
    }


def create_google_recognizer(config: dict[str, Any]) -> Any:
    mode = str(config.get("mode", "sdk") or "sdk")
    use_backend = bool(config.get("use_backend", False))

    if use_backend:
        if GoogleBackendRecognizer is not None:
            logger.info("Loading Google backend recognizer")
            return GoogleBackendRecognizer()
        logger.warning(
            "Google backend recognizer requested but unavailable; falling back to local SDK mode"
        )

    if mode == "streaming" and GoogleStreamingRecognizer is not None:
        return GoogleStreamingRecognizer(config)
    if mode == "async" and GoogleAsyncRecognizer is not None:
        return GoogleAsyncRecognizer(config)

    return GoogleSpeechRecognizer(config=config)


def load_google_recognizer(settings_manager: Any) -> Any:
    """Create a Google recognizer from persisted voice settings."""

    config = _build_google_config(settings_manager)
    logger.info(
        "Loading Google recognizer with mode=%s, backend=%s",
        config.get("mode"),
        config.get("use_backend"),
    )
    return create_google_recognizer(config)
