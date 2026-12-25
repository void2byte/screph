"""Validation helpers for LiteLLM speech provider settings."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

from voice_control.utils.openai_speech import get_litellm_provider_id
from voice_control.utils.litellm_provider_presets import get_litellm_provider_preset
from screph_process.messages import translate


@dataclass(frozen=True)
class LiteLLMProviderValidationResult:
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_valid(self) -> bool:
        return not self.errors


def validate_litellm_provider_settings(
    *,
    model_id: str,
    custom_llm_provider: str = "",
    api_base: str = "",
    api_version: str = "",
    provider_api_key: str = "",
    has_resolved_provider_key: bool = False,
) -> LiteLLMProviderValidationResult:
    errors: list[str] = []
    normalized_model = str(model_id or "").strip()
    normalized_provider = get_litellm_provider_id(
        normalized_model,
        custom_llm_provider=custom_llm_provider,
    )
    normalized_api_base = str(api_base or "").strip()
    normalized_api_version = str(api_version or "").strip()
    normalized_provider_key = str(provider_api_key or "").strip()

    if not normalized_model:
        errors.append(translate("VoiceMessages", "Укажите model id."))

    if normalized_api_base:
        parsed = urlparse(normalized_api_base)
        if not parsed.scheme or not parsed.netloc:
            errors.append(translate("VoiceMessages", "API base должен быть полным URL."))

    preset = get_litellm_provider_preset(normalized_provider)
    if preset is not None and preset.requires_api_version and not normalized_api_version:
        errors.append(translate("VoiceMessages", "Для Azure необходимо указать API version."))

    if str(custom_llm_provider or "").strip() and not (
        normalized_provider_key or has_resolved_provider_key
    ):
        errors.append(
            translate(
                "VoiceMessages",
                "Для custom_llm_provider требуется provider API key или доступный "
                "secret/env.",
            )
        )

    return LiteLLMProviderValidationResult(errors=tuple(errors))
