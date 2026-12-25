"""Explicit execution dispatch; providers are never used as fallbacks."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import replace

from .chatgpt import CHATGPT_KIND, get_chatgpt_service
from .chatgpt_runtime import invoke_chatgpt
from .contracts import LLMInvokeRequest, LLMInvokeResponse
from .lite_runtime import LiteLLMRuntime
from .profiles import LLMProfileService
from .request_profile import resolve_request_profile
from .usage import LLMUsageStore

logger = logging.getLogger(__name__)


class LLMRuntimeRouter:
    def __init__(self, profile_service: LLMProfileService, usage_store: LLMUsageStore | None = None) -> None:
        self.profile_service = profile_service
        self.usage_store = usage_store if usage_store is not None else LLMUsageStore()

    def invoke(self, request: LLMInvokeRequest) -> LLMInvokeResponse:
        profile, model = resolve_request_profile(self.profile_service, request)
        if profile.kind == CHATGPT_KIND:
            response = invoke_chatgpt(get_chatgpt_service(self.profile_service.settings_manager), request, profile, model)
            try:
                self.usage_store.append_response(feature=request.feature, response=response)
            except Exception:
                logger.exception("Could not record completed ChatGPT request usage")
            return response
        return LiteLLMRuntime(self.profile_service, self.usage_store).invoke(
            replace(request, profile_id=profile.id, model_id=model)
        )

    async def ainvoke(self, request: LLMInvokeRequest) -> LLMInvokeResponse:
        profile, model = resolve_request_profile(self.profile_service, request)
        request = replace(request, profile_id=profile.id, model_id=model)
        if profile.kind != CHATGPT_KIND:
            return await LiteLLMRuntime(self.profile_service, self.usage_store).ainvoke(request)
        cancelled = threading.Event()
        original_cancel = request.cancel_requested
        async_request = replace(request, cancel_requested=lambda: cancelled.is_set() or bool(original_cancel and original_cancel()))
        task = asyncio.create_task(asyncio.to_thread(self.invoke, async_request))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled.set()
            # Keep ownership until the child has interrupted its turn and released input files.
            try:
                await task
            except Exception:
                pass
            raise
