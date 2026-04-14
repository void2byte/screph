"""Registry for GUI LLM provider model settings."""

from __future__ import annotations

from . import anthropic, gemini, litellm, local, openai


DYNAMIC_MODEL_PROVIDERS = ("openai", "anthropic", "gemini")

PROVIDER_TITLES = {
    "openai": openai.TITLE,
    "anthropic": anthropic.TITLE,
    "gemini": gemini.TITLE,
    "local": local.TITLE,
    "litellm": litellm.TITLE,
}

PROVIDER_MODELS = {
    "openai": openai.STATIC_MODELS,
    "anthropic": anthropic.STATIC_MODELS,
    "gemini": gemini.STATIC_MODELS,
    "local": local.STATIC_MODELS,
    "litellm": litellm.STATIC_MODELS,
}


def prepare_provider_models_for_ui(
    provider: str, raw_models: object
) -> list[tuple[str, str]]:
    provider = str(provider or "").strip().lower()
    if provider == "openai":
        return openai.prepare_live_models(raw_models)
    if provider == "anthropic":
        return anthropic.prepare_live_models(raw_models)
    if provider == "gemini":
        return gemini.prepare_live_models(raw_models)
    return []
