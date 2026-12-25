import asyncio
import base64
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest

from llm.core.contracts import LLMInvokeRequest, LLMProfile
from llm.core.errors import LLMCancelledError, LLMError, LLMModelNotAllowedError
from llm.core.image_generation import ImageGenerationRuntime, normalize_generated_image
from llm.core.image_inputs import image_input_paths
from llm.core.lite_runtime import LiteLLMRuntime
from llm.core.task_models import TaskModel, model_capabilities


def image_bytes(size=(40, 24)):
    with Image.new("RGB", size, "orange") as image, BytesIO() as stream:
        image.save(stream, format="PNG")
        return stream.getvalue()


class Profiles:
    profile = LLMProfile(
        "p", "Images", "direct", "openai/gpt-image-1", api_base="http://localhost:1234"
    )

    def resolve_profile_and_model(self, **kwargs):
        return self.profile, kwargs["model_id"]

    def get_api_key(self, profile_id):
        return "test-only-key"


def test_api_preserves_multiple_full_resolution_images_in_order(tmp_path):
    paths = []
    for index, size in enumerate(((2300, 4), (800, 400))):
        path = tmp_path / f"{index}.png"
        path.write_bytes(image_bytes(size))
        paths.append(str(path))
    request = LLMInvokeRequest(
        "p",
        "agent",
        "system",
        "user",
        model_id="vision",
        image_paths=tuple(paths),
        preserve_image_resolution=True,
    )
    runtime = LiteLLMRuntime(
        Profiles(), SimpleNamespace(append_response=lambda **kw: None)
    )

    async def completion(kwargs, **ignored):
        content = kwargs["messages"][-1]["content"]
        assert len(content) == 3
        for index, expected in enumerate(((2300, 4), (800, 400))):
            assert content[index]["image_url"]["detail"] == "high"
            with Image.open(
                BytesIO(
                    base64.b64decode(
                        content[index]["image_url"]["url"].split(",", 1)[1]
                    )
                )
            ) as image:
                assert image.size == expected
        return {"choices": [{"message": {"content": "ok"}}]}

    runtime._completion = completion
    assert runtime.invoke(request).image_sent
    with pytest.raises(ValueError, match="either"):
        image_input_paths(replace(request, image_path=paths[0]))


def test_generated_image_is_normalized_without_metadata_and_bounded():
    encoded = base64.b64encode(image_bytes()).decode()
    image = normalize_generated_image(
        encoded, profile_id="p", model_id="m", request_id="r"
    )
    assert (image.width, image.height) == (40, 24)
    assert "png=" not in repr(image)
    with pytest.raises(LLMError, match="missing"):
        normalize_generated_image(None, profile_id="p", model_id="m", request_id="r")


def test_generation_records_received_usage_when_image_output_is_invalid(monkeypatch):
    profiles = Profiles()
    selection = TaskModel("p", "openai/gpt-image-1", "Image", False, True, "test")
    recorded = []

    async def generate(**kwargs):
        return SimpleNamespace(
            data=[SimpleNamespace(b64_json=None)],
            usage={"input_tokens": 50, "output_tokens": 300, "total_tokens": 350},
        )

    monkeypatch.setattr("litellm.aimage_generation", generate)
    runtime = ImageGenerationRuntime(
        profiles, SimpleNamespace(append_response=lambda **kw: recorded.append(kw))
    )
    with pytest.raises(LLMError, match="missing"):
        runtime.generate(selection, profiles.profile, prompt="an image")
    assert len(recorded) == 1
    assert recorded[0]["response"].usage.total_tokens == 350


def test_generation_uses_exact_route_and_no_retry(monkeypatch):
    profiles = Profiles()
    selection = TaskModel("p", "openai/gpt-image-1", "Image", False, True, "test")
    called = []

    async def generate(**kwargs):
        called.append(kwargs)
        assert kwargs["n"] == 1 and kwargs["num_retries"] == 0
        assert kwargs["model"] == selection.model_id and "response_format" not in kwargs
        return SimpleNamespace(
            data=[SimpleNamespace(b64_json=base64.b64encode(image_bytes()).decode())]
        )

    monkeypatch.setattr("litellm.aimage_generation", generate)
    runtime = ImageGenerationRuntime(
        profiles, SimpleNamespace(append_response=lambda **kw: None)
    )
    assert (
        runtime.generate(selection, profiles.profile, prompt="an image").model_id
        == selection.model_id
    )
    with pytest.raises(LLMModelNotAllowedError):
        runtime.generate(
            replace(selection, generates_images=False),
            profiles.profile,
            prompt="an image",
        )
    assert len(called) == 1


def test_cancelled_generation_waits_for_provider_cleanup(monkeypatch):
    profiles = Profiles()
    selection = TaskModel("p", "openai/gpt-image-1", "Image", False, True, "test")
    state = {"entered": False, "closed": False}

    async def generate(**kwargs):
        state["entered"] = True
        try:
            await asyncio.Event().wait()
        finally:
            state["closed"] = True

    monkeypatch.setattr("litellm.aimage_generation", generate)
    runtime = ImageGenerationRuntime(
        profiles, SimpleNamespace(append_response=lambda **kw: None)
    )
    with pytest.raises(LLMCancelledError):
        runtime.generate(
            selection,
            profiles.profile,
            prompt="an image",
            cancelled=lambda: state["entered"],
        )
    assert state["closed"]


def test_capabilities_do_not_treat_image_output_as_annotation_input():
    assert model_capabilities(
        "unknown", {"mode": "image_generation", "supports_vision": True}
    ) == (False, True)
    assert model_capabilities("unknown") == (False, False)
    assert model_capabilities("unknown", {"supports_vision": True, "mode": "chat"}) == (
        True,
        False,
    )
    assert model_capabilities(
        "unknown", {"architecture": "image", "input_modalities": "image"}
    ) == (False, False)
    assert model_capabilities(
        "proxy-alias", {"model_canonical_name": "openai/gpt-image-2.5-flare"}
    ) == (False, True)


def test_catalog_includes_custom_connections_and_keeps_models_on_partial_refresh(
    monkeypatch,
):
    from llm.core import task_models
    from llm.core.catalog import LLMModelInfo

    profiles = {
        name: LLMProfile(
            name, name, "direct", "openai/gpt-4o", api_base="http://localhost:1234"
        )
        for name in ("custom", "offline")
    }
    profiles["disabled"] = replace(profiles["custom"], id="disabled", enabled=False)
    service = SimpleNamespace(
        settings_manager=object(),
        list_profiles=lambda: tuple(profiles.values()),
        get_api_key=lambda _: "test-only-key",
        get_profile=profiles.__getitem__,
    )
    account = SimpleNamespace(
        source="chatgpt_account",
        profile_id="account",
        model_id="vision-account",
        display_label="Account",
    )
    monkeypatch.setattr(
        task_models.LLMConnectionService,
        "list_available_models",
        lambda *a, **kw: [account],
    )
    monkeypatch.setattr(
        task_models,
        "get_chatgpt_service",
        lambda _: SimpleNamespace(
            snapshot=SimpleNamespace(
                models=(
                    SimpleNamespace(id="vision-account", modalities=("text", "image")),
                )
            )
        ),
    )
    refreshed = []

    def refresh(self, profile):
        refreshed.append(profile.id)
        if profile.id == "offline":
            raise ConnectionError("unavailable")
        return [LLMModelInfo("gpt-image-2.5-flare", "Images", "test")]

    monkeypatch.setattr(task_models.LLMModelCatalogService, "list_models", refresh)
    catalog = task_models.discover_task_models(service, refresh=True)
    by_id = {(row.profile_id, row.model_id): row for row in catalog.models}
    assert by_id["account", "vision-account"].accepts_images
    assert not by_id["account", "vision-account"].generates_images
    assert by_id["custom", "gpt-image-2.5-flare"].generates_images
    assert by_id["offline", "openai/gpt-4o"].accepts_images
    assert catalog.failed_profiles == ("offline",)
    assert set(refreshed) == {"custom", "offline"}
    assert not any(key[0] == "disabled" for key in by_id)


def test_installed_litellm_images_adapter_with_local_http_response(monkeypatch):
    import httpx
    import json
    import litellm
    from openai import AsyncOpenAI

    requests = []
    original = litellm.aimage_generation

    def respond(request):
        requests.append(request)
        assert request.url.path.endswith("/images/generations")
        body = json.loads(request.content)
        assert body["model"] == "gpt-image-2.5-sunburst" and body["n"] == 1
        return httpx.Response(
            200,
            json={
                "created": 1,
                "data": [{"b64_json": base64.b64encode(image_bytes()).decode()}],
            },
        )

    async def generate(**kwargs):
        async with AsyncOpenAI(
            api_key="test-only-key",
            base_url="https://local.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        ) as client:
            return await original(**kwargs, client=client)

    monkeypatch.setattr(litellm, "aimage_generation", generate)
    profiles = Profiles()
    selection = TaskModel("p", "gpt-image-2.5-sunburst", "Image", False, True, "test")
    runtime = ImageGenerationRuntime(
        profiles, SimpleNamespace(append_response=lambda **kw: None)
    )
    assert runtime.generate(selection, profiles.profile, prompt="an image").width == 40
    assert len(requests) == 1
