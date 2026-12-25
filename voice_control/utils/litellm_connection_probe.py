"""Connection probes for LiteLLM-backed speech transcription providers."""

from __future__ import annotations

import io
import json
import wave
from dataclasses import dataclass
from typing import Any

from voice_control.utils.litellm_provider_presets import get_litellm_provider_preset
from voice_control.utils.litellm_provider_validation import (
    validate_litellm_provider_settings,
)
from voice_control.utils.litellm_logging import suppress_litellm_payload_logging
from voice_control.utils.openai_speech import (
    get_litellm_provider_id,
    resolve_litellm_provider_api_key,
    to_litellm_transcription_model,
)
from screph_process.messages import translate


@dataclass(frozen=True)
class LiteLLMConnectionProbeResult:
    ok: bool
    status: str
    message: str
    provider_id: str
    model: str
    key_source: str


def build_litellm_transcription_debug_example(
    *,
    model_id: str,
    custom_llm_provider: str = "",
    provider_api_key: str = "",
    api_base: str = "",
    api_version: str = "",
    language: str = "",
    timeout_s: float = 15.0,
    max_retries: int = 0,
) -> str:
    provider_id = get_litellm_provider_id(
        model_id,
        custom_llm_provider=custom_llm_provider,
    )
    preset = get_litellm_provider_preset(provider_id)
    resolution = resolve_litellm_provider_api_key(
        model_id=model_id,
        custom_llm_provider=custom_llm_provider,
        override_key=provider_api_key,
    )
    resolved_model = to_litellm_transcription_model(model_id) or str(model_id or "").strip()
    env_name = (
        str(resolution.secret_name or "").strip()
        or (
            str(preset.expected_env_names[0]).strip()
            if preset and preset.expected_env_names
            else ""
        )
        or "PROVIDER_API_KEY"
    )
    effective_api_base = (
        str(api_base or "").strip()
        or (str(preset.default_api_base or "").strip() if preset else "")
        or (str(preset.api_base_placeholder or "").strip() if preset else "")
        or "https://api.example/v1"
    )
    language_value = str(language or "").strip()
    custom_provider_value = str(custom_llm_provider or "").strip()
    payload: dict[str, Any] = {
        "model": resolved_model,
        "file": ["sample.wav", "<binary-bytes>", "audio/wav"],
        "timeout": float(timeout_s or 15.0),
    }
    if language_value and language_value.lower() != "auto":
        payload["language"] = language_value
    if custom_provider_value:
        payload["custom_llm_provider"] = custom_provider_value
    if str(api_base or "").strip():
        payload["api_base"] = str(api_base).strip()
    if str(api_version or "").strip():
        payload["api_version"] = str(api_version).strip()
    if int(max_retries or 0) > 0:
        payload["max_retries"] = int(max_retries)
    payload["api_key"] = "${" + env_name + "}"

    sections = []
    if provider_id in {"openai", "groq", "openrouter", "hosted_vllm", "azure"}:
        endpoint = effective_api_base.rstrip("/") + "/audio/transcriptions"
        if provider_id == "azure":
            version = str(api_version or "").strip() or "<api-version>"
            endpoint = f"{endpoint}?api-version={version}"
            auth_header = f'  -H "api-key: ${{{env_name}}}" \\'
        else:
            auth_header = f'  -H "Authorization: Bearer ${{{env_name}}}" \\'

        curl_lines = [
            "# cURL example",
            "# Uses an env placeholder; real API key is not copied.",
            f'curl -X POST "{endpoint}" \\',
            auth_header,
            '  -F "file=@sample.wav" \\',
            f'  -F "model={resolved_model}" \\',
        ]
        if language_value and language_value.lower() != "auto":
            curl_lines.append(f'  -F "language={language_value}"')
        else:
            curl_lines[-1] = curl_lines[-1].rstrip(" \\")
        sections.append("\n".join(curl_lines))
    else:
        sections.append(
            "\n".join(
                [
                    "# cURL example",
                    "# Direct provider endpoint is provider-specific for this preset.",
                    "# Use the payload example below with LiteLLM or provider-native docs.",
                ]
            )
        )

    sections.append(
        "\n".join(
            [
                "# LiteLLM payload example",
                json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True),
            ]
        )
    )
    return "\n\n".join(sections)


def _call_litellm_transcription(**kwargs: Any) -> Any:
    with suppress_litellm_payload_logging():
        from litellm import transcription

        return transcription(**kwargs)


def _build_probe_wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x00\x00" * 1600)
    return buffer.getvalue()


def classify_litellm_connection_error(exc: Exception) -> tuple[str, str]:
    status_code = getattr(exc, "status_code", None)
    detail = str(exc or "").strip()
    normalized = detail.lower()
    name = exc.__class__.__name__.lower()

    if isinstance(exc, ModuleNotFoundError) or "no module named" in normalized:
        return "runtime_dependency", detail or translate(
            "VoiceMessages",
            "Не найдена runtime-зависимость.",
        )

    if status_code in (401, 403) or any(
        token in normalized
        for token in (
            "unauthorized",
            "forbidden",
            "invalid api key",
            "incorrect api key",
            "authentication",
            "auth",
        )
    ):
        return "auth", detail or translate(
            "VoiceMessages",
            "Ошибка авторизации у поставщика распознавания речи.",
        )

    if status_code == 429 or any(
        token in normalized
        for token in ("quota", "billing", "credit", "balance", "rate limit")
    ):
        return "quota", detail or translate(
            "VoiceMessages",
            "Квота поставщика распознавания речи исчерпана или запросы ограничены.",
        )

    if status_code == 404 or (
        "model" in normalized
        and any(
            token in normalized
            for token in ("not found", "does not exist", "unknown", "missing")
        )
    ):
        return "model_not_found", detail or translate(
            "VoiceMessages",
            "Модель распознавания речи не найдена у поставщика.",
        )

    if status_code in (400, 404, 422) or any(
        token in normalized
        for token in (
            "api base",
            "api_version",
            "deployment",
            "bad request",
            "invalid url",
            "provider",
            "custom_llm_provider",
        )
    ):
        return "provider_config", detail or translate(
            "VoiceMessages",
            "Конфигурация поставщика распознавания речи некорректна.",
        )

    if any(
        token in normalized
        for token in (
            "timeout",
            "timed out",
            "connection",
            "temporarily unavailable",
            "name resolution",
            "dns",
            "ssl",
            "refused",
            "unreachable",
        )
    ) or "timeout" in name:
        return "network", detail or translate(
            "VoiceMessages",
            "Сетевое соединение с поставщиком распознавания речи недоступно.",
        )

    return "unknown", detail or exc.__class__.__name__


def probe_litellm_transcription_connection(
    *,
    model_id: str,
    custom_llm_provider: str = "",
    provider_api_key: str = "",
    api_base: str = "",
    api_version: str = "",
    language: str = "",
    timeout_s: float = 15.0,
    max_retries: int = 0,
) -> LiteLLMConnectionProbeResult:
    provider_id = get_litellm_provider_id(
        model_id,
        custom_llm_provider=custom_llm_provider,
    )
    preset = get_litellm_provider_preset(provider_id)
    if preset is not None and not preset.supports_connection_probe:
        return LiteLLMConnectionProbeResult(
            ok=False,
            status="provider_config",
            message=translate(
                "VoiceMessages",
                "Для этого поставщика распознавания речи проверка подключения пока не "
                "поддерживается.",
            ),
            provider_id=provider_id,
            model=to_litellm_transcription_model(model_id),
            key_source="missing",
        )

    key_resolution = resolve_litellm_provider_api_key(
        model_id=model_id,
        custom_llm_provider=custom_llm_provider,
        override_key=provider_api_key,
    )
    validation = validate_litellm_provider_settings(
        model_id=model_id,
        custom_llm_provider=custom_llm_provider,
        api_base=api_base,
        api_version=api_version,
        provider_api_key=provider_api_key,
        has_resolved_provider_key=bool(key_resolution.api_key),
    )
    if not validation.is_valid:
        return LiteLLMConnectionProbeResult(
            ok=False,
            status="provider_config",
            message="\n".join(validation.errors),
            provider_id=provider_id,
            model=to_litellm_transcription_model(model_id),
            key_source=key_resolution.source,
        )

    resolved_model = to_litellm_transcription_model(model_id)
    request_kwargs: dict[str, Any] = {
        "model": resolved_model,
        "file": ("probe.wav", _build_probe_wav_bytes(), "audio/wav"),
        "timeout": float(timeout_s or 15.0),
    }
    if key_resolution.api_key:
        request_kwargs["api_key"] = key_resolution.api_key
    if str(api_base or "").strip():
        request_kwargs["api_base"] = str(api_base).strip()
    if str(api_version or "").strip():
        request_kwargs["api_version"] = str(api_version).strip()
    if int(max_retries or 0) > 0:
        request_kwargs["max_retries"] = int(max_retries)
    if str(custom_llm_provider or "").strip():
        request_kwargs["custom_llm_provider"] = str(custom_llm_provider).strip()
    if str(language or "").strip() and str(language).strip().lower() != "auto":
        request_kwargs["language"] = str(language).strip()

    try:
        _call_litellm_transcription(**request_kwargs)
    except Exception as exc:
        status, detail = classify_litellm_connection_error(exc)
        return LiteLLMConnectionProbeResult(
            ok=False,
            status=status,
            message=detail,
            provider_id=provider_id,
            model=resolved_model,
            key_source=key_resolution.source,
        )

    return LiteLLMConnectionProbeResult(
        ok=True,
        status="ok",
        message=translate("VoiceMessages", "Пробный transcription-запрос выполнен успешно."),
        provider_id=provider_id,
        model=resolved_model,
        key_source=key_resolution.source,
    )
