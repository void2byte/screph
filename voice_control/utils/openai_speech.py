"""Helpers for resolving OpenAI Speech configuration in voice_control."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger(__name__)

try:
    from secrets_config import get_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

    def get_secret(key: str, default: str = "") -> str:
        return os.environ.get(key, default)


_MODELS_CACHE_TTL_S = 120.0
_MODELS_CACHE: dict[str, tuple[float, list[str], str]] = {}


@dataclass(frozen=True)
class OpenAIKeyResolution:
    api_key: str
    source: str


def resolve_openai_voice_api_key(
    *,
    use_separate_key: bool = False,
    override_key: str = "",
) -> OpenAIKeyResolution:
    """Resolve the API key for voice_control.

    Priority:
    1. Dedicated voice key when `use_separate_key=True`
    2. Shared OPENAI_API_KEY
    """

    if use_separate_key:
        voice_key = str(override_key or "").strip()
        if not voice_key:
            voice_key = str(get_secret("VOICE_OPENAI_API_KEY", "") or "").strip()
        if voice_key:
            return OpenAIKeyResolution(api_key=voice_key, source="voice_override")

    shared_key = str(get_secret("OPENAI_API_KEY", "") or "").strip()
    if shared_key:
        return OpenAIKeyResolution(api_key=shared_key, source="shared_openai")

    return OpenAIKeyResolution(api_key="", source="missing")


def get_openai_key_source_label(source: str) -> str:
    mapping = {
        "voice_override": "voice_override",
        "shared_openai": "shared_openai",
        "missing": "missing",
    }
    return mapping.get(str(source or "").strip(), "missing")


def normalize_openai_transcription_language(language_code: str) -> str:
    """OpenAI speech endpoints expect a short language code or no language hint."""

    code = str(language_code or "").strip()
    if not code or code.lower() == "auto":
        return ""
    return code.split("-", 1)[0].lower()


def extract_openai_error_message(response: requests.Response) -> str:
    try:
        payload = response.json()
    except Exception:
        payload = None

    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or "").strip()
            if message:
                return message
        message = str(payload.get("message") or "").strip()
        if message:
            return message

    return str(getattr(response, "text", "") or "").strip()


def _looks_like_openai_speech_model(model_id: str) -> bool:
    normalized = str(model_id or "").strip().lower()
    if not normalized:
        return False
    return "transcribe" in normalized or "whisper" in normalized


def list_visible_openai_speech_models(
    api_key: str,
    *,
    timeout_s: float = 12.0,
    force_refresh: bool = False,
) -> tuple[list[str], str]:
    """Return visible OpenAI speech models for the given API key."""

    normalized_key = str(api_key or "").strip()
    if not normalized_key:
        return [], "OpenAI API key is missing."

    key_hash = hashlib.sha256(normalized_key.encode("utf-8")).hexdigest()
    cached = _MODELS_CACHE.get(key_hash)
    now = time.time()
    if (
        not force_refresh
        and cached is not None
        and (now - float(cached[0] or 0.0)) < _MODELS_CACHE_TTL_S
    ):
        return list(cached[1]), str(cached[2] or "")

    try:
        response = requests.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {normalized_key}"},
            timeout=timeout_s,
        )
    except Exception as exc:
        message = f"Failed to reach OpenAI API: {exc}"
        _MODELS_CACHE[key_hash] = (now, [], message)
        return [], message

    if response.status_code != 200:
        detail = extract_openai_error_message(response)
        message = f"OpenAI API returned HTTP {response.status_code}."
        if detail:
            message = f"{message} {detail}"
        _MODELS_CACHE[key_hash] = (now, [], message)
        return [], message

    try:
        payload = response.json()
    except Exception as exc:
        message = f"Failed to parse OpenAI models response: {exc}"
        _MODELS_CACHE[key_hash] = (now, [], message)
        return [], message

    data = payload.get("data", []) if isinstance(payload, dict) else []
    speech_models: list[str] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        if not _looks_like_openai_speech_model(model_id):
            continue
        seen.add(model_id)
        speech_models.append(model_id)

    if not speech_models:
        message = "OpenAI key is valid, but speech models are not visible via /v1/models."
        _MODELS_CACHE[key_hash] = (now, [], message)
        return [], message

    _MODELS_CACHE[key_hash] = (now, list(speech_models), "")
    return speech_models, ""


def resolve_openai_speech_model(
    requested_model: str,
    visible_models: list[str],
) -> Optional[str]:
    """Resolve the final model id to use."""

    normalized_requested = str(requested_model or "").strip()
    normalized_visible = [str(model or "").strip() for model in visible_models if model]

    if not normalized_visible:
        return None

    if not normalized_requested or normalized_requested == "auto":
        return normalized_visible[0]

    if normalized_requested in normalized_visible:
        return normalized_requested

    return None


def invalidate_openai_speech_cache(api_key: str = "") -> None:
    """Invalidate cached model visibility for one key or for all keys."""

    normalized_key = str(api_key or "").strip()
    if not normalized_key:
        _MODELS_CACHE.clear()
        return

    key_hash = hashlib.sha256(normalized_key.encode("utf-8")).hexdigest()
    _MODELS_CACHE.pop(key_hash, None)
