from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from llm.core.adapters.cv import CVLiteLLMClient
from llm.core.access import LLMAccessService
from llm.core.catalog import LLMModelInfo
from llm.core.contracts import LLMInvokeRequest, LLMProfile
from llm.core.errors import LLMAuthError, LLMBudgetExceededError, LLMRateLimitError
from llm.core.lite_runtime import LiteLLMRuntime, _map_litellm_exception
from llm.core.profiles import LLMProfileService, profile_secret_key
from llm.core.usage import LLMUsageEvent, LLMUsageStore
from settings_core.stores import get_nested, set_nested
from vision.auto_tune.config import CV_VLM_TRANSPORT_TIMEOUT_SECONDS


class FakeSettingsManager:
    def __init__(self, data=None):
        self.data = data or {}

    def get_setting(self, key, default=None, expected_type=None):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


class NoopUsageStore:
    def append_response(self, **kwargs):
        return None


def test_llm_profile_service_requires_injected_settings_manager():
    with pytest.raises(ValueError, match="requires an injected settings_manager"):
        LLMProfileService(settings_manager=None)


def test_llm_profile_service_reports_malformed_profiles(monkeypatch):
    import llm.core.profiles as profiles_module

    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "valid": {
                        "label": "Valid",
                        "kind": "direct",
                        "model": "openai/gpt-5-mini",
                    },
                    "bad-kind": {
                        "label": "Bad",
                        "kind": "unknown",
                        "model": "model",
                    },
                    "bad-payload": "not-an-object",
                }
            }
        }
    )
    issues = []
    monkeypatch.setattr(
        profiles_module,
        "report_settings_issue",
        issues.append,
    )
    service = LLMProfileService(settings_manager=manager)

    profiles = service.list_profiles()

    assert [profile.id for profile in profiles] == ["valid"]
    assert {issue.reason for issue in issues} == {"malformed_llm_profile"}
    assert {issue.key for issue in issues} == {
        "llm.profiles.bad-kind",
        "llm.profiles.bad-payload",
    }


def test_llm_profile_write_refuses_to_drop_malformed_payload():
    manager = FakeSettingsManager(
        {"llm": {"profiles": {"bad-payload": "not-an-object"}}}
    )
    service = LLMProfileService(settings_manager=manager)

    with pytest.raises(RuntimeError, match="was not modified"):
        service.save_profile(
            LLMProfile(
                id="valid",
                label="Valid",
                kind="direct",
                model="openai/gpt-5-mini",
            )
        )

    assert get_nested(manager.data, "llm.profiles.bad-payload") == "not-an-object"


class CapturingRuntime(LiteLLMRuntime):
    def __init__(self, profile_service):
        super().__init__(profile_service=profile_service, usage_store=NoopUsageStore())
        self.kwargs = None

    async def _completion(self, kwargs, *, cancel_requested=None):
        self.kwargs = dict(kwargs)
        return {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "total_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 2},
            },
            "_hidden_params": {"response_cost": 0.0012},
            "_request_id": "req-test",
        }


class FakeCatalogService:
    def list_models(self, profile):
        return [
            LLMModelInfo(id=profile.model, label=profile.model, source="proxy"),
            LLMModelInfo(id="fallback", label="fallback", source="proxy"),
        ]


class FakeHttpResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_profile_service_resolves_roles_and_profile_secret_names():
    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "main-proxy": {
                        "label": "Main Proxy",
                        "kind": "proxy",
                        "model": "cv-fast",
                        "api_base": "https://proxy.example/v1",
                    }
                },
                "roles": {"cv": {"profile_id": "main-proxy"}},
            },
            "cv": {"autotune": {"llm": {"provider": "openai", "model": "old"}}},
        }
    )
    seen_keys = []

    def read_secret(key, default=""):
        seen_keys.append(key)
        return "sk-proxy" if key == "LLM_PROFILE_MAIN_PROXY_API_KEY" else default

    service = LLMProfileService(settings_manager=manager, read_secret=read_secret)

    profile = service.resolve_profile(feature="cv")

    assert profile.id == "main-proxy"
    assert profile.kind == "proxy"
    assert profile.model == "cv-fast"
    assert service.get_api_key(profile.id) == "sk-proxy"
    assert profile_secret_key("main-proxy") == "LLM_PROFILE_MAIN_PROXY_API_KEY"
    assert seen_keys == ["LLM_PROFILE_MAIN_PROXY_API_KEY"]


def test_profile_service_can_delete_profile_key():
    deleted = []
    service = LLMProfileService(
        settings_manager=FakeSettingsManager(),
        delete_secret=lambda key: deleted.append(key) or True,
    )

    service.delete_api_key("main-proxy")

    assert deleted == ["LLM_PROFILE_MAIN_PROXY_API_KEY"]


def test_profile_service_resolves_role_model_and_request_override():
    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "main-direct": {
                        "label": "Main Direct",
                        "kind": "direct",
                        "model": "openai/gpt-4.1-mini",
                    }
                },
                "roles": {
                    "test": {
                        "profile_id": "main-direct",
                        "model_id": "openai/gpt-5-mini",
                    }
                },
            }
        }
    )
    service = LLMProfileService(settings_manager=manager)

    profile, effective_model = service.resolve_profile_and_model(feature="test")
    _, overridden_model = service.resolve_profile_and_model(
        profile_id="main-direct",
        feature="test",
        model_id="openai/gpt-5-nano",
    )

    assert profile.id == "main-direct"
    assert effective_model == "openai/gpt-5-mini"
    assert overridden_model == "openai/gpt-5-nano"


def test_cv_adapter_cache_uses_resolved_model_and_actual_roi_prompt(monkeypatch):
    import asyncio
    import numpy as np
    from llm.core.cache import LLMResultCache
    from vision.auto_tune.base import ImageAnalysis
    from llm.core.adapters import cv as module
    model = ["openai/model-a"]
    profile = LLMProfile(id="test", label="Test", kind="direct", model=model[0])
    client = CVLiteLLMClient(SimpleNamespace(cache_results=True), settings_manager=FakeSettingsManager())
    client._ensure_cv_role_profile = lambda: None
    client.profile_service = SimpleNamespace(resolve_profile_and_model=lambda **kwargs: (profile, model[0]))
    invoked = []
    async def invoke(**kwargs):
        invoked.append(kwargs)
        return '{"params":{"threshold1":25},"confidence":0.8}'
    client._invoke_with_image = invoke
    cache = LLMResultCache()
    monkeypatch.setattr(module, "get_cache", lambda: cache)
    monkeypatch.setattr("llm.core.prompts.get_system_prompt", lambda **kwargs: "System")
    image = np.zeros((64, 64, 3), dtype=np.uint8)
    analysis = ImageAnalysis(width=10, height=10)
    async def scenario():
        await client.suggest_params(image, "Edges", analysis)
        await client.suggest_params(image, "Edges", analysis)
        assert len(invoked) == 1
        model[0] = "openai/model-b"
        await client.suggest_params(image, "Edges", analysis)
        analysis.width = 20
        await client.suggest_params(image, "Edges", analysis)
    asyncio.run(scenario())
    assert [request["model_id"] for request in invoked] == ["openai/model-a", "openai/model-b", "openai/model-b"]
    assert all(request["profile_id"] == "test" for request in invoked)


def test_cv_jpeg_encoder_handles_narrow_images_without_leaking_files(monkeypatch, tmp_path):
    import cv2
    import numpy as np
    from llm.core.adapters import cv as module
    monkeypatch.setattr(module.tempfile, "tempdir", str(tmp_path))
    path = module._write_temp_jpeg(np.zeros((4096, 1, 3), dtype=np.uint8))
    assert cv2.imread(str(path)).shape == (1024, 1, 3)
    path.unlink()
    monkeypatch.setattr(module.cv2, "imencode", lambda *args: (False, None))
    with pytest.raises(ValueError, match="encode"):
        module._write_temp_jpeg(np.zeros((8, 8, 3), dtype=np.uint8))
    assert list(tmp_path.iterdir()) == []


def test_cv_client_materializes_managed_role_profile_before_availability():
    manager = FakeSettingsManager(
        {
            "llm": {
                "roles": {
                    "cv": {
                        "profile_id": "openai_direct",
                        "model_id": "openai/gpt-5-mini",
                    }
                }
            }
        }
    )
    client = CVLiteLLMClient(SimpleNamespace(), settings_manager=manager)

    assert client.is_available() is True
    assert get_nested(manager.data, "llm.profiles.openai_direct.label") == "OpenAI"
    assert get_nested(manager.data, "llm.profiles.openai_direct.kind") == "direct"


def test_runtime_builds_proxy_litellm_request_and_parses_usage_cost():
    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "proxy": {
                        "label": "Proxy",
                        "kind": "proxy",
                        "model": "managed-model",
                        "api_base": "https://proxy.example/v1",
                        "timeout_seconds": 30,
                        "retry_count": 1,
                    }
                }
            }
        }
    )
    service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": "sk-proxy",
    )
    runtime = CapturingRuntime(service)

    response = runtime.invoke(
        LLMInvokeRequest(
            profile_id="proxy",
            feature="test",
            system_prompt="system",
            user_prompt="user",
            temperature=0.2,
            max_tokens=123,
            response_format={"type": "json_object"},
            timeout_seconds=9,
            retry_count=4,
            client_request_id="client-req-test",
        )
    )

    assert response.text == "ok"
    assert response.profile_id == "proxy"
    assert response.model == "managed-model"
    assert response.usage.total_tokens == 10
    assert response.usage.cache_read_tokens == 2
    assert response.cost_usd == pytest.approx(0.0012)
    assert response.request_id == "req-test"
    assert runtime.kwargs["model"] == "managed-model"
    assert runtime.kwargs["custom_llm_provider"] == "openai"
    assert runtime.kwargs["api_base"] == "https://proxy.example/v1"
    assert runtime.kwargs["api_key"] == "sk-proxy"
    assert runtime.kwargs["temperature"] == 0.2
    assert runtime.kwargs["max_tokens"] == 123
    assert runtime.kwargs["response_format"] == {"type": "json_object"}
    assert runtime.kwargs["extra_headers"] == {
        "X-Client-Request-Id": "client-req-test"
    }
    assert runtime.kwargs["timeout"] == 9
    assert runtime.kwargs["num_retries"] == 4


def test_runtime_uses_vlm_transport_timeout_for_image_requests_without_override():
    class SecretReader:
        @staticmethod
        def get_api_key(_profile_id):
            return "sk-test"

    runtime = LiteLLMRuntime(
        profile_service=SecretReader(),
        usage_store=NoopUsageStore(),
    )
    kwargs = runtime._completion_kwargs(
        request=LLMInvokeRequest(
            profile_id="proxy",
            feature="test",
            system_prompt="system",
            user_prompt="user",
            image_path="image.jpg",
            timeout_seconds=None,
        ),
        profile=LLMProfile(
            id="proxy",
            label="Proxy",
            kind="proxy",
            model="managed-model",
            timeout_seconds=30,
        ),
        effective_model="managed-model",
        messages=[],
    )

    assert kwargs["timeout"] == CV_VLM_TRANSPORT_TIMEOUT_SECONDS


def test_llm_runtime_and_services_require_injected_profile_service():
    from llm.core.catalog import LLMModelCatalogService
    from llm.core.connections import LLMConnectionService

    with pytest.raises(ValueError, match="injected LLMProfileService"):
        LiteLLMRuntime()
    with pytest.raises(ValueError, match="injected LLMProfileService"):
        LLMModelCatalogService()
    with pytest.raises(ValueError, match="injected LLMProfileService"):
        LLMAccessService()
    with pytest.raises(ValueError, match="injected LLMProfileService"):
        LLMConnectionService()


def test_runtime_completion_respects_cancel_requested(monkeypatch):
    litellm = pytest.importorskip("litellm")

    async def _run():
        started = asyncio.Event()

        async def _slow_completion(**_kwargs):
            started.set()
            await asyncio.sleep(5)

        monkeypatch.setattr(litellm, "acompletion", _slow_completion)
        runtime = LiteLLMRuntime(
            profile_service=object(),
            usage_store=NoopUsageStore(),
        )
        cancelled = {"value": False}
        task = asyncio.create_task(
            runtime._completion(
                {"model": "dummy", "messages": []},
                cancel_requested=lambda: cancelled["value"],
            )
        )
        await started.wait()
        cancelled["value"] = True
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())


@pytest.mark.parametrize("wait_at", ["connect", "chunk"])
def test_stream_cancellation_interrupts_wait_and_closes_the_stream(monkeypatch, wait_at):
    litellm = pytest.importorskip("litellm")
    async def scenario():
        started = asyncio.Event()
        stopped = []
        class Stream:
            def __aiter__(self):
                return self
            async def __anext__(self):
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.append("read")
            async def aclose(self):
                stopped.append("close")
        async def completion(**kwargs):
            if wait_at == "connect":
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.append("connect")
            return Stream()
        monkeypatch.setattr(litellm, "acompletion", completion)
        runtime = LiteLLMRuntime(profile_service=object(), usage_store=NoopUsageStore())
        cancelled = [False]
        task = asyncio.create_task(runtime._stream_completion({}, cancel_requested=lambda: cancelled[0]))
        await started.wait()
        cancelled[0] = True
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
        assert stopped == (["connect"] if wait_at == "connect" else ["read", "close"])
    asyncio.run(scenario())


def test_stream_aggregates_usage_and_closes_successfully(monkeypatch):
    litellm = pytest.importorskip("litellm")
    from llm.core.lite_runtime import _extract_text, _extract_usage
    closed = []
    async def chunks():
        try:
            yield {"choices": [{"delta": {"content": "hello"}}]}
            yield {"choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}}
            yield {"choices": []}
        finally:
            closed.append(True)
    async def completion(**kwargs):
        return chunks()
    monkeypatch.setattr(litellm, "acompletion", completion)
    runtime = LiteLLMRuntime(profile_service=object(), usage_store=NoopUsageStore())
    result = asyncio.run(runtime._stream_completion({}))
    assert _extract_text(result) == "hello"
    assert _extract_usage(result).total_tokens == 5
    assert closed == [True]


@pytest.mark.parametrize("phase", ["request", "stream_close"])
def test_repeated_cancellation_waits_for_owned_cleanup(monkeypatch, phase):
    litellm = pytest.importorskip("litellm")

    async def scenario():
        started = asyncio.Event()
        closing = asyncio.Event()
        release = asyncio.Event()
        closed = []

        async def cleanup():
            closing.set()
            await release.wait()
            closed.append(True)

        class Stream:
            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

            async def aclose(self):
                await cleanup()

        async def completion(**_kwargs):
            if phase == "stream_close":
                return Stream()
            started.set()
            try:
                await asyncio.Future()
            finally:
                await cleanup()

        monkeypatch.setattr(litellm, "acompletion", completion)
        runtime = LiteLLMRuntime(profile_service=object(), usage_store=NoopUsageStore())
        task = asyncio.create_task(
            runtime._completion({}) if phase == "request" else runtime._stream_completion({})
        )
        try:
            if phase == "request":
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
            await asyncio.wait_for(closing.wait(), 2)
            for _ in range(3):
                task.cancel()
                await asyncio.sleep(0)
            assert not task.done()
            assert not closed
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            assert closed == [True]
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_sync_bridge_rejects_nested_loop_without_leaking_coroutine():
    import inspect
    from llm.core.async_bridge import run_sync
    async def scenario():
        coroutine = asyncio.sleep(0)
        with pytest.raises(RuntimeError, match="asynchronous LLM API"):
            run_sync(coroutine)
        assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED
    asyncio.run(scenario())


@pytest.mark.parametrize("algorithm", ["", "dge", "please use Edges"])
def test_cv_response_never_guesses_an_unknown_algorithm(algorithm):
    from llm.core.adapters.cv import _validate_algorithm
    from llm.core.errors import LLMError
    with pytest.raises(LLMError, match="Unknown algorithm"):
        _validate_algorithm(algorithm, ["Edges", "Color"])


def test_runtime_uses_role_model_id_for_effective_model():
    manager = FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "direct": {
                        "label": "Direct",
                        "kind": "direct",
                        "model": "openai/gpt-4.1-mini",
                    }
                },
                "roles": {
                    "test": {
                        "profile_id": "direct",
                        "model_id": "openai/gpt-5-mini",
                    }
                },
            }
        }
    )
    service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": "sk-test",
    )
    runtime = CapturingRuntime(service)

    response = runtime.invoke(
        LLMInvokeRequest(
            profile_id="",
            feature="test",
            system_prompt="system",
            user_prompt="user",
        )
    )

    assert response.model == "openai/gpt-5-mini"
    assert runtime.kwargs["model"] == "openai/gpt-5-mini"


def test_access_service_reads_proxy_budget_and_rate_limits(monkeypatch):
    manager = FakeSettingsManager()
    service = LLMProfileService(
        settings_manager=manager,
        read_secret=lambda key, default="": "sk-proxy",
    )
    seen = {}

    def fake_get(url, *, headers=None, timeout=None):
        seen["url"] = url
        seen["headers"] = headers
        seen["timeout"] = timeout
        return FakeHttpResponse(
            {
                "key": "sk-proxy",
                "info": {
                    "spend": 1.25,
                    "max_budget": 5.0,
                    "budget_duration": "30d",
                    "rpm_limit": 60,
                    "tpm_limit": 12000,
                },
            }
        )

    monkeypatch.setattr("llm.core.access.httpx.get", fake_get)

    status = LLMAccessService(
        profile_service=service,
        catalog_service=FakeCatalogService(),
    ).check_profile(
        LLMProfile(
            id="proxy",
            label="Proxy",
            kind="proxy",
            model="managed-model",
            api_base="https://proxy.example/v1",
        )
    )

    assert status.authenticated is True
    assert status.allowed_models == ("managed-model", "fallback")
    assert status.budget["spend"] == 1.25
    assert status.budget["max_budget"] == 5.0
    assert status.rate_limits["rpm_limit"] == 60
    assert status.rate_limits["tpm_limit"] == 12000
    assert seen["url"] == "https://proxy.example/key/info"
    assert seen["headers"] == {"Authorization": "Bearer sk-proxy"}
    assert seen["timeout"] == 10.0


def test_access_service_marks_direct_openai_profile_without_key_unconfigured():
    service = LLMProfileService(
        settings_manager=FakeSettingsManager(),
        read_secret=lambda key, default="": "",
    )
    status = LLMAccessService(profile_service=service).check_profile(
        LLMProfile(
            id="direct",
            label="Direct",
            kind="direct",
            model="openai/gpt-4o-mini",
        )
    )

    assert status.configured is False
    assert status.authenticated is False
    assert status.error_code == "not_configured"


def test_usage_store_filters_and_summarizes_events(tmp_path):
    store = LLMUsageStore(tmp_path / "usage.jsonl")
    store.append(
        LLMUsageEvent(
            timestamp=10,
            feature="cv",
            profile_id="main",
            model="openai/gpt-5-mini",
            prompt_tokens=7,
            completion_tokens=3,
            total_tokens=10,
            cost_usd=0.001,
            latency_ms=200,
            status="ok",
        )
    )
    store.append(
        LLMUsageEvent(
            timestamp=20,
            feature="test",
            profile_id="other",
            model="openai/gpt-5-mini",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            cost_usd=None,
            latency_ms=50,
            status="error",
            error_code="auth_failed",
        )
    )

    summary = store.summarize(profile_id="main")

    assert summary.event_count == 1
    assert summary.total_tokens == 10
    assert summary.cost_usd == pytest.approx(0.001)
    assert summary.error_count == 0
    assert store.tail(profile_id="main")[0]["feature"] == "cv"
    assert store.summarize().cost_usd is None


def test_usage_tail_bounds_corrupt_lines_and_keeps_utf8_across_chunks(tmp_path, monkeypatch):
    import json
    from llm.core import usage as module

    path = tmp_path / "usage.jsonl"
    middle = json.dumps({"timestamp": 2, "feature": "я" * 1200}, ensure_ascii=False).encode("utf-8")
    path.write_bytes(b'{"timestamp": 1}\n' + b'x' * 10000 + b'\n' + middle + b'\n' + b'{"timestamp": 3, "feature": "\xff"}\n' + b'{"timestamp": 4}')
    monkeypatch.setattr(module, "_MAX_USAGE_RECORD_BYTES", 4096)
    lines = list(module._iter_lines_reverse(path, chunk_size=1024))
    assert all(len(line) <= 4096 for line in lines)
    assert [row["timestamp"] for row in LLMUsageStore(path).tail()] == [1, 2, 4]
    assert LLMUsageStore(path).tail(feature="я" * 1200)[0]["timestamp"] == 2


def test_usage_cleanup_protects_invalid_numbers_and_binds_expiry(tmp_path):
    from dataclasses import replace
    from llm.core.usage import LLMUsagePlanExpiredError, LLMUsageStoreChangedError

    path = tmp_path / "usage.jsonl"
    invalid = b'{"timestamp": NaN}\n{"timestamp": Infinity}\n{"timestamp": 1e400}\n{"timestamp": true}\n'
    path.write_bytes(invalid + b'{"timestamp": 1}\n')
    store = LLMUsageStore(path)
    plan = store.preview_prune(max_events=0, now=10, ttl_seconds=5)
    assert plan.protected_invalid_count == 4
    assert plan.candidate_count == 1
    with pytest.raises(LLMUsageStoreChangedError):
        store.execute_prune(replace(plan, expires_at=100), now=11)
    with pytest.raises(LLMUsagePlanExpiredError):
        store.execute_prune(plan, now=15)
    receipt = store.execute_prune(plan, now=11)
    assert receipt.removed_count == 1
    assert path.read_bytes() == invalid


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_usage_rejects_nonfinite_cleanup_times(tmp_path, value):
    store = LLMUsageStore(tmp_path / "usage.jsonl")
    with pytest.raises(ValueError, match="finite"):
        store.preview_prune(max_events=0, now=value)
    with pytest.raises(ValueError, match="finite"):
        store.preview_prune(max_events=0, ttl_seconds=value)
    plan = store.preview_prune(max_events=0, now=1)
    with pytest.raises(ValueError, match="finite"):
        store.execute_prune(plan, now=value)


@pytest.mark.parametrize(
    ("exc", "error_type", "code"),
    [
        (RuntimeError("invalid api key"), LLMAuthError, "auth_failed"),
        (RuntimeError("429 rate limit"), LLMRateLimitError, "rate_limited"),
        (RuntimeError("budget exceeded"), LLMBudgetExceededError, "budget_exceeded"),
    ],
)
def test_litellm_exception_mapping(exc, error_type, code):
    mapped = _map_litellm_exception(exc)

    assert isinstance(mapped, error_type)
    assert mapped.code == code
