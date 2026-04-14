from __future__ import annotations

from llm.core.base_provider import LLMConfig, LLMProviderError
from llm.core.cache import get_cache
from llm.core.runtime import CoreLLMSettings, create_provider


def build_core_settings(llm_settings) -> CoreLLMSettings:
    return CoreLLMSettings(
        provider=str(getattr(llm_settings, "provider", "openai") or "openai"),
        model=str(getattr(llm_settings, "model", "gpt-4o") or "gpt-4o"),
        api_key=getattr(llm_settings, "api_key", None),
        base_url=getattr(llm_settings, "base_url", None),
        temperature=float(getattr(llm_settings, "temperature", 0.3) or 0.3),
        retry_count=int(getattr(llm_settings, "retry_count", 0) or 0),
        custom_prompt=getattr(llm_settings, "custom_prompt", None),
    )


def create_cv_provider(llm_settings):
    return create_provider(build_core_settings(llm_settings))


__all__ = ["LLMConfig", "LLMProviderError", "get_cache", "create_cv_provider"]
