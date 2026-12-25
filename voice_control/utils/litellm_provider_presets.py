"""Provider presets for LiteLLM-backed speech transcription settings."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LiteLLMProviderPreset:
    provider_id: str
    display_name: str
    default_api_base: str = ""
    api_base_placeholder: str = ""
    default_custom_llm_provider: str = ""
    model_placeholders: tuple[str, ...] = ()
    expected_env_names: tuple[str, ...] = ()
    requires_api_version: bool = False
    supports_connection_probe: bool = True


_PRESETS: dict[str, LiteLLMProviderPreset] = {
    "openai": LiteLLMProviderPreset(
        provider_id="openai",
        display_name="OpenAI",
        default_api_base="https://api.openai.com/v1",
        api_base_placeholder="https://api.openai.com/v1",
        default_custom_llm_provider="openai",
        model_placeholders=("openai/gpt-4o-mini-transcribe", "openai/whisper-1"),
        expected_env_names=(
            "LLM_PROFILE_OPENAI_DIRECT_API_KEY",
            "VOICE_OPENAI_API_KEY",
        ),
    ),
    "groq": LiteLLMProviderPreset(
        provider_id="groq",
        display_name="Groq",
        default_api_base="https://api.groq.com/openai/v1",
        api_base_placeholder="https://api.groq.com/openai/v1",
        default_custom_llm_provider="groq",
        model_placeholders=("groq/whisper-large-v3",),
        expected_env_names=("VOICE_GROQ_API_KEY", "GROQ_API_KEY"),
    ),
    "deepgram": LiteLLMProviderPreset(
        provider_id="deepgram",
        display_name="Deepgram",
        default_api_base="https://api.deepgram.com",
        api_base_placeholder="https://api.deepgram.com",
        default_custom_llm_provider="deepgram",
        model_placeholders=("deepgram/nova-3", "deepgram/whisper-large"),
        expected_env_names=("VOICE_DEEPGRAM_API_KEY", "DEEPGRAM_API_KEY"),
    ),
    "azure": LiteLLMProviderPreset(
        provider_id="azure",
        display_name="Azure OpenAI",
        api_base_placeholder="https://YOUR-RESOURCE.openai.azure.com",
        default_custom_llm_provider="azure",
        model_placeholders=("azure/whisper-1",),
        expected_env_names=("VOICE_AZURE_API_KEY", "AZURE_API_KEY"),
        requires_api_version=True,
    ),
    "openrouter": LiteLLMProviderPreset(
        provider_id="openrouter",
        display_name="OpenRouter",
        default_api_base="https://openrouter.ai/api/v1",
        api_base_placeholder="https://openrouter.ai/api/v1",
        default_custom_llm_provider="openrouter",
        model_placeholders=("openrouter/openai/gpt-4o-mini-transcribe",),
        expected_env_names=("VOICE_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
    ),
    "hosted_vllm": LiteLLMProviderPreset(
        provider_id="hosted_vllm",
        display_name="Hosted vLLM",
        default_api_base="http://localhost:8000/v1",
        api_base_placeholder="http://localhost:8000/v1",
        default_custom_llm_provider="openai",
        model_placeholders=("hosted_vllm/whisper-large-v3",),
        expected_env_names=(
            "VOICE_HOSTED_VLLM_API_KEY",
            "HOSTED_VLLM_API_KEY",
        ),
    ),
}


def get_litellm_provider_preset(provider_id: str) -> LiteLLMProviderPreset | None:
    return _PRESETS.get(str(provider_id or "").strip().lower())


def list_litellm_provider_presets() -> tuple[LiteLLMProviderPreset, ...]:
    return tuple(_PRESETS.values())


def get_litellm_model_placeholder(provider_id: str) -> str:
    preset = get_litellm_provider_preset(provider_id)
    if not preset or not preset.model_placeholders:
        return ""
    return preset.model_placeholders[0]


def format_expected_env_names(provider_id: str) -> str:
    preset = get_litellm_provider_preset(provider_id)
    if not preset or not preset.expected_env_names:
        return ""
    return ", ".join(preset.expected_env_names)
