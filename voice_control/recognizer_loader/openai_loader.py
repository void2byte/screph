"""Loader for OpenAI Speech recognizer."""

from __future__ import annotations

import logging

from voice_control.recognizers.openai_recognizer import OpenAISpeechRecognizer

logger = logging.getLogger(__name__)


def load_openai_recognizer(settings_manager):
    """Create the OpenAI Speech recognizer from persisted voice settings."""

    openai_settings = settings_manager.get_setting("voice_recognition.openai", {}) or {}
    config = {
        "model": openai_settings.get("model", "whisper-1"),
        "language": openai_settings.get("language", "auto"),
        "use_separate_key": bool(openai_settings.get("use_separate_key", False)),
    }
    logger.info("Loading OpenAI Speech recognizer with config: %s", config)
    return OpenAISpeechRecognizer(config)
