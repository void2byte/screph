from __future__ import annotations

from .contracts import LLMInvokeRequest, LLMInvokeResponse
from .router import LLMRuntimeRouter
from .profiles import LLMProfileService


def invoke_llm(
    request: LLMInvokeRequest,
    *,
    profile_service: LLMProfileService | None = None,
) -> LLMInvokeResponse:
    if profile_service is None:
        raise ValueError("invoke_llm requires an injected LLMProfileService")
    return LLMRuntimeRouter(profile_service).invoke(request)


__all__ = ["invoke_llm", "LLMRuntimeRouter"]
