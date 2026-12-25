"""Utilities package for voice control system.

Imports are intentionally lazy: some utilities integrate with Screph runtime
paths and logging, while reusable config helpers should stay importable in
standalone voice_control deployments.
"""

from __future__ import annotations

from typing import Any


_EXPORTS = {
    "ConfigHelper": ("voice_control.utils.config_helper", "ConfigHelper"),
    "ConfigChangeEvent": ("voice_control.utils.config_helper", "ConfigChangeEvent"),
    "ConfigError": ("voice_control.utils.config_helper", "ConfigError"),
    "get_voice_control_config": (
        "voice_control.utils.config_helper",
        "get_voice_control_config",
    ),
    "invalidate_openai_speech_cache": (
        "voice_control.utils.openai_speech",
        "invalidate_openai_speech_cache",
    ),
    "list_visible_openai_speech_models": (
        "voice_control.utils.openai_speech",
        "list_visible_openai_speech_models",
    ),
    "normalize_openai_transcription_language": (
        "voice_control.utils.openai_speech",
        "normalize_openai_transcription_language",
    ),
    "resolve_openai_speech_model": (
        "voice_control.utils.openai_speech",
        "resolve_openai_speech_model",
    ),
    "resolve_openai_voice_api_key": (
        "voice_control.utils.openai_speech",
        "resolve_openai_voice_api_key",
    ),
}

__all__ = list(_EXPORTS)

__version__ = "1.0.0"
__author__ = "Voice Control Team"
__description__ = "Utilities for voice control system"


def _load_export_module(module_name: str):
    if module_name == "voice_control.utils.config_helper":
        import voice_control.utils.config_helper as module
    elif module_name == "voice_control.utils.openai_speech":
        import voice_control.utils.openai_speech as module
    else:
        raise RuntimeError(
            f"Unknown voice_control.utils export module: {module_name}"
        )
    return module


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(_load_export_module(module_name), attr_name)
    globals()[name] = value
    return value
