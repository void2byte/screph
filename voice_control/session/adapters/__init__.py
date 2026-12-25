"""Concrete adapters for the portable voice session service.

Provider and hardware libraries are imported lazily by their concrete
sessions, never by this package initializer.
"""

__all__: list[str] = []
from .google import GOOGLE_CAPABILITY_DESCRIPTORS, GoogleProviderFactory
from .openai import (
    OPENAI_BATCH_MODEL,
    OPENAI_BATCH_MODEL_CATALOG,
    OPENAI_CAPABILITY_DESCRIPTORS,
    OPENAI_REALTIME_MODEL,
    OPENAI_REALTIME_SESSION_MODEL,
    OPENAI_REALTIME_TRANSCRIPTION_MODEL,
    OPENAI_REALTIME_TRANSCRIPTION_MODELS,
    OpenAIProviderFactory,
    normalize_openai_realtime_transcription_model,
)
from .yandex import YANDEX_CAPABILITY_DESCRIPTORS, YandexProviderFactory

__all__ = [
    "GOOGLE_CAPABILITY_DESCRIPTORS",
    "GoogleProviderFactory",
    "OPENAI_BATCH_MODEL",
    "OPENAI_BATCH_MODEL_CATALOG",
    "OPENAI_CAPABILITY_DESCRIPTORS",
    "OPENAI_REALTIME_MODEL",
    "OPENAI_REALTIME_SESSION_MODEL",
    "OPENAI_REALTIME_TRANSCRIPTION_MODEL",
    "OPENAI_REALTIME_TRANSCRIPTION_MODELS",
    "OpenAIProviderFactory",
    "normalize_openai_realtime_transcription_model",
    "YANDEX_CAPABILITY_DESCRIPTORS",
    "YandexProviderFactory",
]
