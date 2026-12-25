from __future__ import annotations

import asyncio
import base64
import io
import time
from pathlib import Path
from typing import Any

from .contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from .errors import (
    LLMAuthError,
    LLMBudgetExceededError,
    LLMCancelledError,
    LLMError,
    LLMModelNotAllowedError,
    LLMNotConfiguredError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from .profiles import LLMProfileService
from .request_profile import resolve_request_profile
from .usage import LLMUsageStore
from .async_bridge import await_with_cancellation, finish_cleanup, run_sync
from .execution_policy import governed_request
from .image_inputs import image_input_paths
from vision.auto_tune.config import CV_VLM_TRANSPORT_TIMEOUT_SECONDS
from screph_process.messages import translate


class LiteLLMRuntime:
    def __init__(
        self,
        profile_service: LLMProfileService | None = None,
        usage_store: LLMUsageStore | None = None,
    ) -> None:
        if profile_service is None:
            raise ValueError(
                "LiteLLMRuntime requires an injected LLMProfileService"
            )
        self.profile_service = profile_service
        self.usage_store = usage_store if usage_store is not None else LLMUsageStore()

    def invoke(self, request: LLMInvokeRequest) -> LLMInvokeResponse:
        return run_sync(self.ainvoke(request))

    async def ainvoke(self, request: LLMInvokeRequest) -> LLMInvokeResponse:
        profile, effective_model = resolve_request_profile(self.profile_service, request)
        _validate_profile(profile, self.profile_service.get_api_key(profile.id))

        with governed_request(request, profile, effective_model) as (bounded, ticket):
            result = await self._ainvoke_prepared(bounded, profile, effective_model)
            if ticket is not None:
                ticket.complete(result)
            return result

    async def _ainvoke_prepared(self, request, profile, effective_model):

        started = time.perf_counter()
        image_b64s = tuple(_image_to_b64_jpeg(str(path), max_size=None if request.preserve_image_resolution else 1024)
                           for path in image_input_paths(request))
        messages = _build_messages(
            system_prompt=request.system_prompt,
            user_prompt=request.user_prompt,
            image_b64s=image_b64s,
            detail="high" if request.preserve_image_resolution else "low",
        )
        kwargs = self._completion_kwargs(
            request=request,
            profile=profile,
            effective_model=effective_model,
            messages=messages,
        )

        try:
            if request.stream:
                response = await self._stream_completion(
                    kwargs,
                    on_stream_delta=request.on_stream_delta,
                    cancel_requested=request.cancel_requested,
                    on_usage=request.on_usage,
                )
            else:
                response = await self._completion(
                    kwargs,
                    cancel_requested=request.cancel_requested,
                )
        except asyncio.CancelledError as exc:
            raise LLMCancelledError("LLM request cancelled") from exc
        except Exception as exc:
            raise _map_litellm_exception(exc) from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        text = _extract_text(response)
        usage = _extract_usage(response)
        cost = _extract_cost(response, kwargs)
        request_id = _extract_request_id(response)
        result = LLMInvokeResponse(
            text=text,
            profile_id=profile.id,
            model=effective_model,
            usage=usage,
            cost_usd=cost,
            image_sent=bool(image_b64s),
            latency_ms=latency_ms,
            request_id=request_id,
        )
        try:
            self.usage_store.append_response(feature=request.feature, response=result)
        except Exception:
            pass
        return result

    async def _completion(
        self,
        kwargs: dict[str, Any],
        *,
        cancel_requested=None,
    ) -> Any:
        from litellm import acompletion

        return await await_with_cancellation(acompletion(**kwargs), cancel_requested)

    async def _stream_completion(
        self,
        kwargs: dict[str, Any],
        *,
        on_stream_delta=None,
        cancel_requested=None,
        on_usage=None,
    ) -> Any:
        from litellm import acompletion

        async def collect_stream():
            chunks = await acompletion(**{**kwargs, "stream": True})
            text_parts: list[str] = []
            metadata = {}
            try:
                async for chunk in chunks:
                    for key in ("usage", "_hidden_params", "id", "_request_id"):
                        value = _get_attr_or_item(chunk, key, None)
                        if value is not None:
                            metadata[key] = value
                    delta = _extract_stream_delta(chunk)
                    if on_usage and _get_attr_or_item(chunk, "usage", None) is not None:
                        on_usage(_extract_usage(chunk))
                    if delta:
                        text_parts.append(delta)
                        if callable(on_stream_delta):
                            try:
                                on_stream_delta(delta)
                            except Exception:
                                pass
            finally:
                await finish_cleanup(chunks.aclose())
            return {**metadata, "choices": [{"message": {"content": "".join(text_parts)}}]}

        return await await_with_cancellation(collect_stream(), cancel_requested)

    def _completion_kwargs(
        self,
        *,
        request: LLMInvokeRequest,
        profile: LLMProfile,
        effective_model: str,
        messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        api_key = self.profile_service.get_api_key(profile.id)
        timeout = _request_timeout_seconds(request, profile)
        retry_count = (
            int(request.retry_count)
            if request.retry_count is not None
            else int(profile.retry_count)
        )
        kwargs: dict[str, Any] = {
            "model": _runtime_model_name(profile, effective_model),
            "messages": messages,
            "timeout": timeout,
            "num_retries": retry_count,
        }
        if api_key:
            kwargs["api_key"] = api_key
        if profile.api_base:
            kwargs["api_base"] = profile.api_base
        if profile.kind == "proxy":
            kwargs["custom_llm_provider"] = "openai"
        if request.temperature is not None:
            kwargs["temperature"] = float(request.temperature)
        if request.max_tokens is not None:
            kwargs["max_tokens"] = int(request.max_tokens)
        if request.response_format:
            kwargs["response_format"] = dict(request.response_format)
        if request.client_request_id:
            kwargs["extra_headers"] = {
                "X-Client-Request-Id": str(request.client_request_id)
            }
        return kwargs


def _validate_profile(profile: LLMProfile, api_key: str) -> None:
    if profile.kind not in {"direct", "proxy"}:
        raise LLMNotConfiguredError("Use LLMRuntimeRouter for account-based connections")
    if profile.kind == "proxy" and not profile.api_base:
        raise LLMNotConfiguredError(f"LiteLLM Proxy URL is missing for {profile.id}")
    if profile.kind == "proxy" and not api_key:
        raise LLMNotConfiguredError(f"LiteLLM Proxy virtual key is missing for {profile.id}")
    if profile.kind == "direct" and _direct_profile_requires_key(profile) and not api_key:
        raise LLMNotConfiguredError(f"API key is missing for LLM profile {profile.id}")


def _direct_profile_requires_key(profile: LLMProfile) -> bool:
    if profile.id in {"custom_openai_compat", "ollama_local", "lmstudio_local"}:
        return False
    model = profile.model.lower()
    if model.startswith(("ollama/", "lm_studio/", "local/")):
        return False
    if profile.api_base and not model.startswith(("openai/", "anthropic/", "gemini/")):
        return False
    return True


def _runtime_model_name(profile: LLMProfile, effective_model: str) -> str:
    model = str(effective_model or profile.model or "").strip()
    if profile.kind == "proxy":
        return model
    return model


def _request_timeout_seconds(request: LLMInvokeRequest, profile: LLMProfile) -> float:
    if request.timeout_seconds is not None:
        return float(request.timeout_seconds)
    if request.feature == "cv" or request.image_path or request.image_paths:
        return float(CV_VLM_TRANSPORT_TIMEOUT_SECONDS)
    return float(profile.timeout_seconds)


def _build_messages(
    *,
    system_prompt: str,
    user_prompt: str,
    image_b64s: tuple[str, ...] = (),
    detail: str = "low",
) -> list[dict[str, Any]]:
    user_content: Any
    if image_b64s:
        user_content = [
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{image_b64}",
                    "detail": detail,
                },
            } for image_b64 in image_b64s
        ]
        user_content.append({"type": "text", "text": user_prompt})
    else:
        user_content = user_prompt
    messages: list[dict[str, Any]] = []
    if str(system_prompt or "").strip():
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})
    return messages


def _image_to_b64_jpeg(image_path: str | None, max_size: int | None = 1024, quality: int = 85) -> str | None:
    if not image_path:
        return None
    path = Path(image_path)
    if not path.exists():
        raise ValueError(translate("LlmMessages", "Файл изображения не найден"))
    from PIL import Image

    with Image.open(path) as source, source.convert("RGB") as img:
        if max_size is not None:
            img.thumbnail((max_size, max_size))
        with io.BytesIO() as buf:
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")


def _extract_text(response: Any) -> str:
    try:
        choice = _get_attr_or_item(response, "choices", [])[0]
        message = _get_attr_or_item(choice, "message", {})
        content = _get_attr_or_item(message, "content", "")
    except Exception:
        content = ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = _get_attr_or_item(item, "text", None)
            if isinstance(text, str):
                parts.append(text)
        return "\n".join(parts).strip()
    return ""


def _extract_stream_delta(chunk: Any) -> str:
    try:
        choice = _get_attr_or_item(chunk, "choices", [])[0]
        delta = _get_attr_or_item(choice, "delta", {})
        content = _get_attr_or_item(delta, "content", "")
        return content if isinstance(content, str) else ""
    except Exception:
        return ""


def _extract_usage(response: Any) -> LLMUsage:
    usage = _get_attr_or_item(response, "usage", None) or {}
    prompt = _to_int(_get_attr_or_item(usage, "prompt_tokens", 0))
    completion = _to_int(_get_attr_or_item(usage, "completion_tokens", 0))
    total = _to_int(_get_attr_or_item(usage, "total_tokens", prompt + completion))
    prompt_details = _get_attr_or_item(usage, "prompt_tokens_details", {}) or {}
    return LLMUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cache_read_tokens=_to_int(_get_attr_or_item(prompt_details, "cached_tokens", 0)),
        cache_write_tokens=_to_int(_get_attr_or_item(usage, "cache_creation_input_tokens", 0)),
    )


def _extract_cost(response: Any, kwargs: dict[str, Any]) -> float | None:
    hidden = _get_attr_or_item(response, "_hidden_params", {}) or {}
    for key in ("response_cost", "cost"):
        value = _get_attr_or_item(hidden, key, None)
        if value is not None:
            try:
                return float(value)
            except Exception:
                pass
    try:
        from litellm import completion_cost

        cost = completion_cost(completion_response=response, model=kwargs.get("model"))
        return float(cost) if cost is not None else None
    except Exception:
        return None


def _extract_request_id(response: Any) -> str | None:
    for key in ("_request_id", "request_id", "x_request_id"):
        value = _get_attr_or_item(response, key, None)
        if value:
            return str(value)
    hidden = _get_attr_or_item(response, "_hidden_params", None)
    if hidden is not None:
        for key in ("request_id", "x_request_id", "x-request-id"):
            value = _get_attr_or_item(hidden, key, None)
            if value:
                return str(value)
    response_id = _get_attr_or_item(response, "id", None)
    if response_id:
        return str(response_id)
    return None


def _map_litellm_exception(exc: Exception) -> LLMError:
    name = type(exc).__name__.lower()
    message = str(exc)
    lowered = message.lower()
    if name == "contextwindowexceedederror" or getattr(exc, "code", None) in {
        "context_length_exceeded", "context_window_exceeded", "contextWindowExceeded",
    }:
        return LLMError("The selected model's context window was exceeded.", code="context_window_exceeded")
    if "authentication" in name or "auth" in lowered or "invalid api key" in lowered:
        return LLMAuthError(message)
    if "ratelimit" in name or "rate limit" in lowered or "429" in lowered:
        return LLMRateLimitError(message)
    if "budget" in lowered or "spend" in lowered:
        return LLMBudgetExceededError(message)
    if "not allowed" in lowered or "model access" in lowered or "model_not_allowed" in lowered:
        return LLMModelNotAllowedError(message)
    if "timeout" in name or "timed out" in lowered:
        return LLMTimeoutError(message)
    return LLMError(message, code="provider_error")


def _get_attr_or_item(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0
