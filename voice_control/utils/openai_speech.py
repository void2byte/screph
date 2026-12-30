"""Helpers for resolving OpenAI Speech configuration in voice_control."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import Optional

import requests
from voice_control.utils.litellm_provider_presets import get_litellm_provider_preset

logger = logging.getLogger(__name__)

try:
    from utils.secrets_config import get_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

    def get_secret(key: str, default: str = "") -> str:
        from utils.secret_types import SecretBackendError

        raise SecretBackendError(key, "secrets_config is unavailable")


_MODELS_CACHE_TTL_S = 120.0
_MODELS_CACHE: dict[str, tuple[float, list[str], str]] = {}


@dataclass(frozen=True)
class OpenAIKeyResolution:
    api_key: str
    source: str


@dataclass(frozen=True)
class LiteLLMProviderKeyResolution:
    provider_id: str
    api_key: str
    source: str
    secret_name: str


def _llm_openai_profile_secret_name() -> str:
    try:
        from llm.core.profiles import profile_secret_key

        return profile_secret_key("openai_direct")
    except Exception:
        logger.exception("Failed to resolve LLM OpenAI profile secret name")
        return "LLM_PROFILE_OPENAI_DIRECT_API_KEY"


def resolve_openai_voice_api_key(
    *,
    use_separate_key: bool = False,
    override_key: str = "",
) -> OpenAIKeyResolution:
    """Resolve the API key for voice_control.

    Priority:
    1. Dedicated voice key when `use_separate_key=True`
    2. OpenAI direct connection key from the main LLM settings
    """

    if use_separate_key:
        voice_key = str(override_key or "").strip()
        if not voice_key:
            voice_key = str(get_secret("VOICE_OPENAI_API_KEY", "") or "").strip()
        if voice_key:
            return OpenAIKeyResolution(api_key=voice_key, source="voice_override")

    llm_profile_secret = _llm_openai_profile_secret_name()
    llm_profile_key = str(get_secret(llm_profile_secret, "") or "").strip()
    if llm_profile_key:
        return OpenAIKeyResolution(api_key=llm_profile_key, source="llm_openai_profile")

    return OpenAIKeyResolution(api_key="", source="missing")


def get_litellm_provider_id(
    model_id: str,
    *,
    custom_llm_provider: str = "",
) -> str:
    normalized_model = str(model_id or "").strip().lower()
    provider = str(custom_llm_provider or "").strip().lower()
    if "/" in normalized_model:
        model_provider = normalized_model.split("/", 1)[0].strip()
        if model_provider and (not provider or provider == "openai"):
            return model_provider
    if provider:
        return provider
    if not normalized_model:
        return ""
    if "/" in normalized_model:
        return normalized_model.split("/", 1)[0].strip()
    if is_openai_transcription_model(normalized_model):
        return "openai"
    return ""


def get_litellm_provider_secret_names(provider_id: str) -> tuple[str, ...]:
    preset = get_litellm_provider_preset(provider_id)
    if preset and preset.expected_env_names:
        secret_names = [
            str(name).strip() for name in preset.expected_env_names if str(name).strip()
        ]
        secret_names.extend(
            ["VOICE_LITELLM_PROVIDER_API_KEY", "LITELLM_PROVIDER_API_KEY"]
        )
        unique_names: list[str] = []
        for secret_name in secret_names:
            if secret_name not in unique_names:
                unique_names.append(secret_name)
        return tuple(unique_names)

    normalized = re.sub(r"[^a-z0-9]+", "_", str(provider_id or "").strip().lower())
    normalized = normalized.strip("_").upper()
    if not normalized:
        return ("VOICE_LITELLM_PROVIDER_API_KEY", "LITELLM_PROVIDER_API_KEY")
    return (
        f"VOICE_{normalized}_API_KEY",
        f"{normalized}_API_KEY",
        "VOICE_LITELLM_PROVIDER_API_KEY",
        "LITELLM_PROVIDER_API_KEY",
    )


def resolve_litellm_provider_api_key(
    *,
    model_id: str = "",
    custom_llm_provider: str = "",
    override_key: str = "",
) -> LiteLLMProviderKeyResolution:
    provider_id = get_litellm_provider_id(
        model_id,
        custom_llm_provider=custom_llm_provider,
    )
    secret_names = get_litellm_provider_secret_names(provider_id)
    normalized_override = str(override_key or "").strip()
    if normalized_override:
        return LiteLLMProviderKeyResolution(
            provider_id=provider_id,
            api_key=normalized_override,
            source="provider_override",
            secret_name=secret_names[0],
        )

    for index, secret_name in enumerate(secret_names):
        api_key = str(get_secret(secret_name, "") or "").strip()
        if api_key:
            return LiteLLMProviderKeyResolution(
                provider_id=provider_id,
                api_key=api_key,
                source="provider_secret" if index == 0 else "provider_env",
                secret_name=secret_name,
            )

    return LiteLLMProviderKeyResolution(
        provider_id=provider_id,
        api_key="",
        source="missing",
        secret_name=secret_names[0],
    )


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


def _looks_like_openai_file_transcription_model(model_id: str) -> bool:
    normalized = str(model_id or "").strip().lower()
    if normalized in {"gpt-live-transcribe", "gpt-realtime-whisper"}:
        return False
    return _looks_like_openai_speech_model(normalized)


def is_openai_transcription_model(model_id: str) -> bool:
    """Return True for legacy/bare OpenAI speech ids and `openai/...` routes."""

    normalized = str(model_id or "").strip().lower()
    if not normalized or normalized == "auto":
        return True
    if normalized.startswith("openai/"):
        return True
    if "/" in normalized:
        return False
    return _looks_like_openai_speech_model(normalized)


def to_litellm_transcription_model(model_id: str) -> str:
    """Normalize legacy OpenAI ids to LiteLLM provider-prefixed model names."""

    normalized = str(model_id or "").strip()
    if not normalized:
        return "openai/whisper-1"
    if is_openai_transcription_model(normalized):
        bare_model = normalized.split("/", 1)[-1]
        return f"openai/{bare_model}"
    return normalized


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
        if not _looks_like_openai_file_transcription_model(model_id):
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
    if normalized_requested.lower().startswith("openai/"):
        normalized_requested = normalized_requested.split("/", 1)[1]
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
