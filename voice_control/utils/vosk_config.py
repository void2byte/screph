"""Helpers for normalized access to Vosk settings."""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Tuple

from .vosk_paths import get_vosk_models_dir, resolve_vosk_model_path


DEFAULT_VOSK_SETTINGS: Dict[str, Any] = {
    "model_path": os.fspath(get_vosk_models_dir() / "vosk-model-small-ru-0.22"),
    "language": "ru",
    "sample_rate": 16000,
    "punctuation_enabled": False,
    "punctuation_model_path": os.fspath(
        get_vosk_models_dir() / "vosk-recasepunc-ru-0.22"
    ),
}


def _read_optional_setting(source: Any, key: str, default: Any = None) -> Any:
    if source is None:
        return default

    getter = getattr(source, "get", None)
    if callable(getter):
        try:
            value = getter(key, default)
            return default if value is None else value
        except Exception:
            return default

    getter = getattr(source, "get_setting", None)
    if callable(getter):
        try:
            value = getter(key, default)
            return default if value is None else value
        except Exception:
            return default

    return default


def _pick_first_non_empty(sources: Iterable[Any], key: str) -> Any:
    for source in sources:
        value = _read_optional_setting(source, key, None)
        if value not in (None, "", {}):
            return value
    return None


def resolve_vosk_settings(
    settings_manager: Any = None,
    *,
    config_helper: Any = None,
    default_mode: str = "batch",
) -> Tuple[Dict[str, Any], Tuple[str, ...]]:
    """Return normalized Vosk settings and legacy keys that were used."""

    settings = dict(DEFAULT_VOSK_SETTINGS)
    settings["mode"] = default_mode

    manager_nested = _read_optional_setting(settings_manager, "voice_recognition.vosk", {})
    local_nested = _read_optional_setting(config_helper, "voice_recognition.vosk", {})

    for source in (manager_nested, local_nested):
        if not isinstance(source, dict):
            continue

        for key, value in source.items():
            if value in (None, ""):
                continue
            settings[key] = value

    for path_key in ("model_path", "punctuation_model_path"):
        raw_path = settings.get(path_key)
        if raw_path not in (None, ""):
            settings[path_key] = resolve_vosk_model_path(raw_path)

    return settings, ()
