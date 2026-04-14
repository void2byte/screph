"""Utilities package for voice control system.

Пакет утилит для системы голосового управления,
включающий логирование, валидацию, аудио помощники и другие инструменты.
"""

from .logger import PerformanceLogger
from .validator import InputValidator, ValidationLevel, ValidationResult
from .config_helper import (
    ConfigHelper,
    ConfigFormat,
    ConfigSchema,
    ConfigChangeEvent,
    ConfigError,
    get_voice_control_config,
)
from .openai_speech import (
    invalidate_openai_speech_cache,
    list_visible_openai_speech_models,
    normalize_openai_transcription_language,
    resolve_openai_speech_model,
    resolve_openai_voice_api_key,
)
from .vosk_config import resolve_vosk_settings

__all__ = [
    # Main classes
    "PerformanceLogger",
    "InputValidator",
    "ConfigHelper",
    "get_voice_control_config",
    # Validator types
    "ValidationLevel",
    "ValidationResult",
    # Config types
    "ConfigFormat",
    "ConfigSchema",
    "ConfigChangeEvent",
    "ConfigError",
    "invalidate_openai_speech_cache",
    "list_visible_openai_speech_models",
    "normalize_openai_transcription_language",
    "resolve_openai_speech_model",
    "resolve_openai_voice_api_key",
    "resolve_vosk_settings",
]

__version__ = "1.0.0"
__author__ = "Voice Control Team"
__description__ = "Utilities for voice control system"
