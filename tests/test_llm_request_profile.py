"""Prepared image tasks cannot drift to a replacement connection."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from llm.core.adapters import cv
from llm.core.contracts import LLMInvokeRequest, LLMProfile
from llm.core.errors import LLMError
from llm.core.lite_runtime import LiteLLMRuntime
from llm.core.profiles import LLMProfileService
from llm.core.router import LLMRuntimeRouter
from tests.test_cv_autotune_sync_ui import _FakeSettingsManager, _set_llm_profile
from vision.auto_tune.config import AutoTuneConfig


def test_cv_encoding_race_rejects_replaced_profile_before_transport(monkeypatch):
    settings = _FakeSettingsManager()
    _set_llm_profile(
        settings, profile_id="cv-test", label="CV", kind="direct", model="vision"
    )
    profiles = LLMProfileService(settings)
    frozen = profiles.get_profile("cv-test")
    client = cv.CVLiteLLMClient(
        AutoTuneConfig().llm, settings_manager=settings, frozen_route=(frozen, "vision")
    )
    temporary, dispatched = [], []
    encode = cv._write_temp_jpeg

    def replace_endpoint(image):
        path = encode(image)
        temporary.append(path)
        profiles.save_profile(replace(frozen, api_base="https://replacement.invalid"))
        return path

    async def completion(*args, **kwargs):
        dispatched.append(kwargs)
        raise AssertionError("A changed connection must not receive the image")

    monkeypatch.setattr(cv, "_write_temp_jpeg", replace_endpoint)
    monkeypatch.setattr(LiteLLMRuntime, "_completion", completion)
    with pytest.raises(LLMError, match="connection changed"):
        asyncio.run(
            client._invoke_with_image(
                image=np.zeros((8, 8, 3), np.uint8),
                system_prompt="system",
                user_prompt="user",
            )
        )
    assert temporary and not any(path.exists() for path in temporary)
    assert not dispatched


@pytest.mark.parametrize("entry", ["invoke", "ainvoke"])
def test_transport_rechecks_profile_after_router_resolution(entry, monkeypatch):
    frozen = LLMProfile("test", "Prepared", "direct", "vision")
    resolutions, dispatched = [], []

    def resolve(**kwargs):
        resolutions.append(kwargs)
        return (
            frozen
            if len(resolutions) == 1
            else replace(frozen, api_base="https://replacement.invalid")
        ), "vision"

    profiles = SimpleNamespace(resolve_profile_and_model=resolve)
    runtime = LLMRuntimeRouter(
        profiles, SimpleNamespace(append_response=lambda **kwargs: None)
    )

    async def completion(*args, **kwargs):
        dispatched.append(kwargs)
        raise AssertionError("Transport must enforce the prepared profile")

    monkeypatch.setattr(LiteLLMRuntime, "_completion", completion)
    request = LLMInvokeRequest(
        "test",
        "agent",
        "system",
        "user",
        model_id="vision",
        expected_profile=frozen,
    )
    with pytest.raises(LLMError, match="connection changed"):
        if entry == "invoke":
            runtime.invoke(request)
        else:
            asyncio.run(runtime.ainvoke(request))
    assert len(resolutions) == 2 and not dispatched
