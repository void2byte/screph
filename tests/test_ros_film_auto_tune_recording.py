import asyncio
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import numpy as np
import pytest

from application_test_lab.ros_film.auto_tune_runtime import CVRecordingRuntime, canonical
from application_test_lab.ros_film.auto_tune_recording import _ObservedCVClient, USER_GOAL
from llm.core.adapters.cv import _write_temp_jpeg
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from llm.core.errors import LLMCancelledError, LLMError
from vision.auto_tune.base import ImageAnalysis
from vision.auto_tune.config import LLMSettings


class Provider:
    calls = 0

    async def ainvoke(self, request):
        self.calls += 1
        return LLMInvokeResponse(text=json.dumps({"algorithm": "Contours", "confidence": .91,
            "reasoning": "Fixture only", "params": {"contour_circ_min": .8}}),
            profile_id=request.profile_id, model=request.model_id, image_sent=True,
            usage=LLMUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            request_id="original-provider-receipt", latency_ms=44)


def sample(tmp_path):
    path = tmp_path / "sample.jpg"
    path.write_bytes(b"bounded-test-image")
    request = LLMInvokeRequest(profile_id="cv-test", model_id="fixture-model", feature="cv",
        system_prompt="system", user_prompt="goal", image_path=str(path), retry_count=0)
    binding = {"source": "exact-pixels", "config": "exact-config"}
    return path, request, binding


def recorded(tmp_path):
    path, request, binding = sample(tmp_path)
    provider = Provider()
    root = tmp_path / "recording"
    runtime = CVRecordingRuntime(root, mode="record", binding=binding,
        expected_jpeg_sha256=sha256(path.read_bytes()).hexdigest(), delegate=provider)
    asyncio.run(runtime.ainvoke(request))
    evidence = runtime.finish(parsed={"algorithm": "Contours"}, receipt={"accepted": True})
    return root, request, binding, evidence, provider


def test_replay_returns_raw_text_without_usage_identity_or_network_fallback(tmp_path):
    root, request, binding, evidence, provider = recorded(tmp_path)
    runtime = CVRecordingRuntime(root, mode="replay", binding=binding,
        expected_jpeg_sha256=sha256((root / "request.jpg").read_bytes()).hexdigest(),
        expected_manifest_sha256=evidence["manifest_sha256"], delegate=provider)
    response = asyncio.run(runtime.ainvoke(replace(request, client_request_id="new-local-id")))
    assert provider.calls == 1 and runtime.delegate is None
    assert response.text == runtime.document["origin"]["response_text"]
    assert response.usage == LLMUsage() and response.request_id is None
    assert not response.image_sent and response.cost_usd is None and response.latency_ms == 0
    assert runtime.document["origin"]["usage"]["total_tokens"] == 120
    assert runtime.finish(parsed={"algorithm": "Contours"}, receipt={"fresh": True})["model_invocations"] == 0


@pytest.mark.parametrize("field,value", [("user_prompt", "other"), ("model_id", "other"),
    ("temperature", .9), ("system_prompt", "other")])
def test_replay_refuses_changed_request_without_network(tmp_path, field, value):
    root, request, binding, evidence, provider = recorded(tmp_path)
    runtime = CVRecordingRuntime(root, mode="replay", binding=binding,
        expected_jpeg_sha256=sha256((root / "request.jpg").read_bytes()).hexdigest(),
        expected_manifest_sha256=evidence["manifest_sha256"])
    with pytest.raises(ValueError, match="does not match"):
        asyncio.run(runtime.ainvoke(replace(request, **{field: value})))
    assert provider.calls == 1


@pytest.mark.parametrize("change", ["binding", "manifest", "image", "missing_pin"])
def test_replay_refuses_modified_or_unpinned_artifacts(tmp_path, change):
    root, request, binding, evidence, provider = recorded(tmp_path)
    if change == "binding":
        binding = {"source": "different"}
    elif change == "manifest":
        (root / "recording.json").write_bytes(b"{}")
    elif change == "image":
        (root / "request.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError):
        CVRecordingRuntime(root, mode="replay", binding=binding,
            expected_jpeg_sha256="0" * 64,
            expected_manifest_sha256=None if change == "missing_pin" else evidence["manifest_sha256"])
    assert provider.calls == 1


def test_recording_is_one_shot_and_cancelled_request_never_calls_provider(tmp_path):
    path, request, binding = sample(tmp_path)
    provider = Provider()
    runtime = CVRecordingRuntime(tmp_path / "record", mode="record", binding=binding,
        expected_jpeg_sha256=sha256(path.read_bytes()).hexdigest(), delegate=provider)
    with pytest.raises(LLMCancelledError):
        asyncio.run(runtime.ainvoke(replace(request, cancel_requested=lambda: True)))
    assert provider.calls == 0
    asyncio.run(runtime.ainvoke(request))
    with pytest.raises(ValueError, match="exactly one"):
        asyncio.run(runtime.ainvoke(request))
    assert provider.calls == 1


def test_captured_answer_can_finish_offline_after_owner_failure_without_second_call(tmp_path):
    path, request, binding = sample(tmp_path)
    provider = Provider()
    root = tmp_path / "capture"
    image_sha = sha256(path.read_bytes()).hexdigest()
    original = CVRecordingRuntime(root, mode="record", binding=binding,
        expected_jpeg_sha256=image_sha, delegate=provider)
    response = asyncio.run(original.ainvoke(request))
    assert not (root / "recording.json").exists()
    captured = (root / "response.json").read_bytes()
    recovery = CVRecordingRuntime(root, mode="recover", binding=binding,
        expected_jpeg_sha256=image_sha, expected_manifest_sha256=sha256(captured).hexdigest(), delegate=provider)
    assert asyncio.run(recovery.ainvoke(request)).text == response.text
    evidence = recovery.finish(parsed={"fresh_parser": True}, receipt={"fresh_owner": True})
    assert evidence["model_invocations"] == 0 and provider.calls == 1
    assert recovery.document["origin"] == original.document["origin"]
    assert (root / "response.json").read_bytes() == captured
    assert json.loads((root / "recording.json").read_bytes())["owner_receipt"] == {"fresh_owner": True}


def test_late_cancelled_response_is_saved_but_never_returned_for_application(tmp_path):
    path, request, binding = sample(tmp_path)
    provider = Provider()
    runtime = CVRecordingRuntime(tmp_path / "cancelled", mode="record", binding=binding,
        expected_jpeg_sha256=sha256(path.read_bytes()).hexdigest(), delegate=provider)
    original_call = provider.ainvoke
    async def late(request):
        response = await original_call(request)
        runtime.cancel.set()
        return response
    provider.ainvoke = late
    with pytest.raises(LLMCancelledError):
        asyncio.run(runtime.ainvoke(request))
    assert not runtime.in_flight and runtime.document["origin"]["cancelled"]
    assert (runtime.directory / "response.json").exists()
    assert not (runtime.directory / "recording.json").exists()


def test_raw_response_replay_passes_real_combined_parser_and_retains_image_contract(tmp_path):
    image = np.zeros((48, 96, 3), np.uint8)
    image[8:40, 20:70] = 220
    jpeg = _write_temp_jpeg(image)
    expected = sha256(jpeg.read_bytes()).hexdigest()
    jpeg.unlink()
    root = tmp_path / "native"
    profile = LLMProfile(id="fixture", label="Fixture", kind="chatgpt", model="fixture-model")
    binding = {"pixels": sha256(image.tobytes()).hexdigest()}
    provider = Provider()

    def client(runtime):
        settings = SimpleNamespace(get_setting=lambda key, default=None, **kw: default,
                                   set_setting=lambda *args, **kw: None)
        instance = _ObservedCVClient(LLMSettings(), settings_manager=settings,
            frozen_route=(profile, profile.model), runtime=runtime)
        instance.profile_service.get_profile = lambda identity: profile
        return instance

    runtime = CVRecordingRuntime(root, mode="record", binding=binding,
        expected_jpeg_sha256=expected, delegate=provider)
    original = client(runtime)
    result = original.suggest_algorithm_with_params_sync(image, ImageAnalysis(width=96, height=48),
        ["Contours", "Canny"], USER_GOAL)
    assert result[0].algorithm == "Contours" and result[1].params == {"contour_circ_min": .8}
    evidence = runtime.finish(parsed=original.parsed, receipt={"fixture": True})
    replay = CVRecordingRuntime(root, mode="replay", binding=binding, expected_jpeg_sha256=expected,
        expected_manifest_sha256=evidence["manifest_sha256"])
    repeated = client(replay)
    progress = []
    again = repeated.suggest_algorithm_with_params_sync(image, ImageAnalysis(width=96, height=48),
        ["Contours", "Canny"], USER_GOAL, progress_callback=progress.append)
    assert again == result and repeated.parsed == original.parsed and provider.calls == 1
    assert any("записанный ответ" in text for text in progress)
    assert not any(text.startswith("Отправляем VLM") for text in progress)
    replay.finish(parsed=repeated.parsed, receipt={"new_fixture": True})
    # Invalid stored JSON is not converted into a canned recommendation.
    document = json.loads((root / "recording.json").read_bytes())
    document["origin"]["response_text"] = "not a JSON response"
    raw = canonical(document)
    (root / "recording.json").write_bytes(raw)
    broken = CVRecordingRuntime(root, mode="replay", binding=binding, expected_jpeg_sha256=expected,
        expected_manifest_sha256=sha256(raw).hexdigest())
    with pytest.raises(LLMError, match="Invalid combined response"):
        client(broken).suggest_algorithm_with_params_sync(image, ImageAnalysis(width=96, height=48),
            ["Contours", "Canny"], USER_GOAL)
