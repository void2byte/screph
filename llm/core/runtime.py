from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .base_provider import BaseLLMProvider, LLMConfig
from .openai_provider import OpenAIProvider
from .anthropic_provider import AnthropicProvider
from .gemini_provider import GeminiProvider
from .local_provider import LocalProvider
from .contracts import LLMTextRequest, LLMTextResponse


@dataclass
class CoreLLMSettings:
    provider: str
    model: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    temperature: float = 0.3
    retry_count: int = 0
    custom_prompt: Optional[str] = None


def create_provider(settings: CoreLLMSettings) -> BaseLLMProvider:
    llm_config = LLMConfig(
        api_key=settings.api_key,
        model=settings.model,
        base_url=settings.base_url,
        temperature=settings.temperature,
        retry_count=settings.retry_count,
        custom_prompt=settings.custom_prompt,
    )
    provider_name = (settings.provider or "openai").lower()
    if provider_name == "openai":
        return OpenAIProvider(llm_config)
    if provider_name == "anthropic":
        return AnthropicProvider(llm_config)
    if provider_name == "gemini":
        return GeminiProvider(llm_config)
    if provider_name == "local":
        return LocalProvider(llm_config)
    if provider_name == "litellm":
        return OpenAIProvider(llm_config)
    return OpenAIProvider(llm_config)


def generate_text(
    settings: CoreLLMSettings,
    system_prompt: str,
    user_prompt: str,
    temperature: Optional[float] = None,
) -> str:
    provider = create_provider(settings)
    return provider.generate_text_sync(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
    )


def generate_text_response(
    settings: CoreLLMSettings,
    request: LLMTextRequest,
) -> LLMTextResponse:
    provider = create_provider(settings)
    text = provider.generate_text_sync(
        system_prompt=request.system_prompt,
        user_prompt=request.user_prompt,
        temperature=request.temperature,
    )
    return LLMTextResponse(
        text=text,
        provider=settings.provider,
        model=settings.model,
    )
