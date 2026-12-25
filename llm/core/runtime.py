from __future__ import annotations

from .contracts import LLMInvokeRequest, LLMInvokeResponse
from .router import LLMRuntimeRouter
from .profiles import LLMProfileService


def generate_text(
    *,
    profile_id: str,
    feature: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float | None = None,
    max_tokens: int | None = None,
    settings_manager=None,
) -> str:
    service = LLMProfileService(settings_manager=settings_manager)
    response = LLMRuntimeRouter(service).invoke(
        LLMInvokeRequest(
            profile_id=profile_id,
            feature=feature,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    )
    return response.text


def invoke(
    request: LLMInvokeRequest,
    *,
    settings_manager=None,
) -> LLMInvokeResponse:
    return LLMRuntimeRouter(
        LLMProfileService(settings_manager=settings_manager)
    ).invoke(request)


__all__ = ["generate_text", "invoke"]
