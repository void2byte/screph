"""
LLM интеграция для автоподбора параметров CV.

Поддерживаемые провайдеры:
- OpenAI GPT-4 Vision
- Anthropic Claude 3.5
- Локальные модели (Ollama, LM Studio)
"""

from .base_provider import BaseLLMProvider, LLMProviderError
from .openai_provider import OpenAIProvider
from .anthropic_provider import AnthropicProvider
from .gemini_provider import GeminiProvider
from .local_provider import LocalProvider
from .cache import LLMResultCache
from .contracts import (
    LLMTextRequest,
    LLMTextResponse,
    LLMInvokeRequest,
    LLMInvokeResponse,
    CodegenRequest,
    CodegenResponse,
)
from .runtime import (
    CoreLLMSettings,
    create_provider,
    generate_text,
    generate_text_response,
)
from .service import invoke_llm

__all__ = [
    "BaseLLMProvider",
    "LLMProviderError",
    "OpenAIProvider",
    "AnthropicProvider",
    "GeminiProvider",
    "LocalProvider",
    "LLMResultCache",
    "LLMTextRequest",
    "LLMTextResponse",
    "LLMInvokeRequest",
    "LLMInvokeResponse",
    "CodegenRequest",
    "CodegenResponse",
    "CoreLLMSettings",
    "create_provider",
    "generate_text",
    "generate_text_response",
    "invoke_llm",
]
