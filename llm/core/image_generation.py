"""Explicit, bounded image output via the existing LiteLLM dependency."""

import asyncio
import base64
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import time
import logging

from .async_bridge import await_with_cancellation, run_sync
from .contracts import LLMInvokeResponse, LLMProfile, LLMUsage
from .errors import LLMCancelledError, LLMError, LLMModelNotAllowedError
from .execution_policy import require_metered_execution
from .lite_runtime import (
    _extract_cost,
    _extract_request_id,
    _map_litellm_exception,
    _validate_profile,
    _get_attr_or_item,
)
from .task_models import TaskModel, OPENAI_IMAGE_MODELS
from .usage import LLMUsageStore

MAX_GENERATED_BYTES = 24 * 1024 * 1024
MAX_GENERATED_PIXELS = 24_000_000


@dataclass(frozen=True)
class GeneratedImage:
    png: bytes = field(repr=False)
    width: int
    height: int
    content_sha256: str
    profile_id: str
    model_id: str
    request_id: str


def normalize_generated_image(
    encoded: str, *, profile_id: str, model_id: str, request_id: str
) -> GeneratedImage:
    if (
        not isinstance(encoded, str)
        or not encoded
        or len(encoded) > MAX_GENERATED_BYTES * 4 // 3 + 4
    ):
        raise LLMError(
            "Generated image is missing or exceeds the byte limit",
            code="invalid_image_output",
        )
    raw = base64.b64decode(encoded, validate=True)
    from PIL import Image

    with Image.open(BytesIO(raw)) as source:
        if (
            source.width * source.height > MAX_GENERATED_PIXELS
            or getattr(source, "n_frames", 1) != 1
        ):
            raise LLMError(
                "Generated image exceeds the pixel limit or has multiple frames",
                code="invalid_image_output",
            )
        with source.convert("RGB") as image, BytesIO() as output:
            image.save(output, format="PNG")
            png = output.getvalue()
            if len(png) > MAX_GENERATED_BYTES:
                raise LLMError(
                    "Normalized image exceeds the byte limit",
                    code="invalid_image_output",
                )
            return GeneratedImage(
                png,
                image.width,
                image.height,
                "sha256:" + sha256(png).hexdigest(),
                profile_id,
                model_id,
                request_id,
            )


class ImageGenerationRuntime:
    def __init__(self, profile_service, usage_store=None):
        self.profiles = profile_service
        self.usage = usage_store if usage_store is not None else LLMUsageStore()

    def generate(
        self,
        selection: TaskModel,
        profile: LLMProfile,
        *,
        prompt: str,
        size="1024x1024",
        cancelled=None,
    ):
        return run_sync(
            self._generate(
                selection, profile, prompt=prompt, size=size, cancelled=cancelled
            )
        )

    async def _generate(self, selection, profile, *, prompt, size, cancelled):
        if not selection.generates_images or profile.kind == "chatgpt":
            raise LLMModelNotAllowedError(
                "The selected transport does not support generated image output"
            )
        if (
            not prompt.strip()
            or len(prompt) > 8000
            or size not in {"1024x1024", "1536x1024", "1024x1536"}
        ):
            raise ValueError("Invalid image generation prompt or size")
        current, model = self.profiles.resolve_profile_and_model(
            profile_id=selection.profile_id,
            model_id=selection.model_id,
            feature="agent",
        )
        if current != profile or model != selection.model_id:
            raise LLMModelNotAllowedError("The selected connection changed")
        key = self.profiles.get_api_key(profile.id)
        _validate_profile(profile, key, model)
        # A text-only execution budget must never authorize an unmetered image job.
        require_metered_execution("image_generation")
        if cancelled and cancelled():
            raise LLMCancelledError()
        from litellm import aimage_generation

        runtime_model = model
        if model in OPENAI_IMAGE_MODELS or profile.kind == "proxy":
            runtime_model = "openai/" + model.removeprefix("openai/")
        kwargs = dict(
            model=runtime_model,
            prompt=prompt,
            n=1,
            size=size,
            timeout=180,
            num_retries=0,
        )
        if key:
            kwargs["api_key"] = key
        if profile.api_base:
            kwargs["api_base"] = profile.api_base
        # GPT Image returns base64 by contract and does not accept response_format.
        if not model.removeprefix("openai/").startswith("gpt-image-"):
            kwargs["response_format"] = "b64_json"
        started = time.monotonic()
        try:
            response = await await_with_cancellation(
                aimage_generation(**kwargs), cancelled
            )
        except asyncio.CancelledError as exc:
            raise LLMCancelledError() from exc
        except Exception as exc:
            raise _map_litellm_exception(exc) from exc
        request_id = _extract_request_id(response) or ""
        self._record_usage(response, kwargs, profile.id, model, request_id, started)
        if cancelled and cancelled():
            raise LLMCancelledError()
        data = getattr(response, "data", None)
        if not data or len(data) != 1:
            raise LLMError(
                "The provider did not return exactly one image",
                code="invalid_image_output",
            )
        item = data[0]
        encoded = (
            item.get("b64_json")
            if isinstance(item, dict)
            else getattr(item, "b64_json", None)
        )
        return normalize_generated_image(
            encoded, profile_id=profile.id, model_id=model, request_id=request_id
        )

    def _record_usage(self, response, kwargs, profile_id, model, request_id, started):
        """Account for a received response even when review rejects its pixels."""
        raw_usage = _get_attr_or_item(response, "usage", None)
        usage = LLMUsage(
            prompt_tokens=int(_get_attr_or_item(raw_usage, "input_tokens", 0) or 0),
            completion_tokens=int(
                _get_attr_or_item(raw_usage, "output_tokens", 0) or 0
            ),
            total_tokens=int(_get_attr_or_item(raw_usage, "total_tokens", 0) or 0),
        )
        try:
            self.usage.append_response(
                feature="agent",
                response=LLMInvokeResponse(
                    "",
                    profile_id,
                    model,
                    usage=usage,
                    cost_usd=_extract_cost(response, kwargs),
                    latency_ms=int((time.monotonic() - started) * 1000),
                    request_id=request_id,
                ),
            )
        except Exception:
            logging.getLogger(__name__).warning(
                "Could not record image-generation usage metadata"
            )
