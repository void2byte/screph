"""Loader for OpenAI Speech recognizer."""

from __future__ import annotations

import logging

from voice_control.recognizers.openai_recognizer import OpenAISpeechRecognizer
from voice_control.runtime_settings import OpenAIRecognizerRuntimeSettings
from voice_control.utils.safe_logging import safe_config_summary

logger = logging.getLogger(__name__)


def load_openai_recognizer(settings_manager):
    """Create the OpenAI Speech recognizer from persisted voice settings."""

    config = OpenAIRecognizerRuntimeSettings.load(settings_manager).to_loader_config()
    logger.info(
        "Loading OpenAI Speech recognizer with config: %s",
        safe_config_summary(
            config,
            allowed_keys=(
                "model",
                "language",
                "use_separate_key",
                "api_base",
                "api_version",
                "custom_llm_provider",
                "max_retries",
            ),
        ),
    )
    return OpenAISpeechRecognizer(config)
