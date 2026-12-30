"""Provider-boundary regressions. All providers are local deterministic doubles."""

from dataclasses import replace
import asyncio
import json
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from ai_agent.chat import llm_bridge
from ai_agent.chat.answer_stream import AgentAnswerStream
from ai_agent.chat.contracts import (
    AgentAttachmentContext,
    AgentChatRequest,
    AgentChatResult,
)
from ai_agent.chat.image_payload import AgentImageError, prepare_image_payload
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.run_ledger import AgentRunLedger
from ai_agent.chat.session_worker import AgentChatWorker
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionResult, ActionStatus
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from llm.core.errors import LLMCancelledError, LLMError


@pytest.fixture
def provider(monkeypatch):
    calls = []

    def invoke(request):
        calls.append(request)
        return LLMInvokeResponse(
            '{"answer":"Готово","warnings":[],"proposed_actions":[]}',
            "unit-profile",
            "unit-model",
            usage=LLMUsage(21, 13, 34),
        )

    runtime = SimpleNamespace(invoke=invoke)

    class Profiles:
        def __init__(self, **kwargs):
            pass

        def get_role_selection(self, role):
            return SimpleNamespace(
                profile_id="unit-profile", model_id="unit-model", role=role
            )

    class Connections:
        def __init__(self, **kwargs):
            pass

        def ensure_role_profile(self, role):
            pass

    monkeypatch.setattr(
        llm_bridge,
        "_load_llm_primitives",
        lambda: (
            Connections,
            RuntimeError,
            LLMInvokeRequest,
            Profiles,
            lambda **kwargs: runtime,
        ),
    )
    return runtime, calls


def request(**kwargs):
    return AgentChatRequest(
        "request-1",
        "session-1",
        "Объясни текущее состояние; ничего не меняй.",
        **kwargs,
    )


@pytest.mark.parametrize("mode", ["text_only", "text_with_images", "text_with_artifacts", "selected_full_context"])
@pytest.mark.parametrize("continuation", [False, True])
def test_large_user_task_is_dispatched_whole_in_every_payload_mode(
    provider, tmp_path, mode, continuation
):
    text = 'Пояснение с "кавычками".\n' * 2500 + " НЕ ТРОГАЙ ЗАБЛОКИРОВАННЫЕ."
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="budget")
    built = build_workspace_chat_request(
        store, text=text, invocation_context={}, context_snapshot={},
        settings=SimpleNamespace(context_payload_mode=mode),
    )
    assert built.text == text
    assert "context_budget" not in built.metadata and "run_limits" not in built.metadata
    if continuation:
        built = replace(built, metadata={**built.metadata, "task_memory": {
            "goal_and_constraints": text, "decisions": [], "observations": [],
        }})
    result = llm_bridge.run_agent_llm_chat_request(built, settings_manager=None)
    assert result.status == "completed", result.as_dict()
    assert len(provider[1]) == 1
    payload = json.loads(provider[1][0].user_prompt.split("\n\n", 1)[1])
    assert payload["task"] == text
    if continuation:
        assert payload["task_memory"]["goal_and_constraints"] == text


def test_large_task_has_no_local_transport_size_limit(provider, tmp_path):
    text = "x" * (1024 * 1024 + 1)
    built = build_workspace_chat_request(
        AgentWorkspaceStore(sessions_root=tmp_path, session_id="large-task"),
        text=text, invocation_context={}, context_snapshot={},
    )
    result = llm_bridge.run_agent_llm_chat_request(built, settings_manager=None)
    assert built.text == text and result.status == "completed"
    assert len(provider[1]) == 1
    payload = json.loads(provider[1][0].user_prompt.split("\n\n", 1)[1])
    assert payload["task"] == text


def test_complete_system_instructions_and_response_schema_reach_provider(provider, monkeypatch):
    system = "X" * (64 * 1024 + 1)
    monkeypatch.setattr(llm_bridge, "_system_prompt", lambda *args, **kwargs: system)
    result = llm_bridge.run_agent_llm_chat_request(request(), settings_manager=None)
    assert result.status == "completed" and len(provider[1]) == 1
    call = provider[1][0]
    assert call.system_prompt == system and call.response_format
    assert "final_prompt_budget" not in result.diagnostics


def test_model_context_failure_offers_recovery_without_retry_or_task_loss(provider):
    original = request()

    def fail(call):
        provider[1].append(call)
        raise LLMError("private provider details", code="context_window_exceeded")

    provider[0].invoke = fail
    result = llm_bridge.run_agent_llm_chat_request(original, settings_manager=None)
    assert result.status == "blocked"
    assert result.diagnostics["code"] == "agent.model_context_limit"
    assert len(provider[1]) == 1
    assert original.text in provider[1][0].user_prompt
    assert "private provider details" not in result.answer
    assert "новый чат" in result.answer


def test_rejected_task_memory_cannot_block_a_new_task(provider, tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="large-memory")
    previous = {"phase": "blocked", "goal_and_constraints": "old constraint " * 10000}
    store.write_task_memory(previous)
    built = build_workspace_chat_request(
        store, text="Объясни состояние.", invocation_context={}, context_snapshot={}
    )
    result = llm_bridge.run_agent_llm_chat_request(built, settings_manager=None)
    assert result.status == "completed"
    assert store.load_task_memory() == previous
    assert "old constraint" not in provider[1][0].user_prompt


def test_structured_stream_only_emits_answer_and_handles_unicode():
    seen = []
    stream = AgentAnswerStream(seen.append, tool_reply=True)
    for piece in [
        '{"type":"answer","arguments":"{}","answer":"При',
        "вет\\nм",
        "ир \\u26",
        '03"}',
    ]:
        stream(piece)
    assert "".join(seen) == "Привет\nмир ☃"
    tool = AgentAnswerStream(seen.append, tool_reply=True)
    tool('{"type":"tool","tool":"delete","arguments":"{secret}","answer":""}')
    assert "".join(seen) == "Привет\nмир ☃"


@pytest.mark.parametrize("error_type", (ToolCallCancelled, LLMCancelledError))
def test_cancelled_provider_keeps_observed_usage_and_unknown_remainder(provider, caplog, error_type):
    def interrupted(call):
        call.on_usage(LLMUsage(30, 7, 37))
        raise error_type("interrupted")

    provider[0].invoke = interrupted
    result = llm_bridge.run_agent_llm_chat_request(request(), settings_manager=None)
    assert result.status == "cancelled" and not result.proposed_actions
    assert result.usage["total_tokens"] == 37
    assert result.usage["usage_complete"] is False
    assert result.usage["llm_calls"] == 1
    assert not [record for record in caplog.records if record.exc_info]


def test_worker_cancellation_does_not_replace_known_usage():
    def run(*args, **kwargs):
        worker.cancel()
        return AgentChatResult(
            "request-1", "session-1", "completed", usage={"total_tokens": 37}
        )

    worker = AgentChatWorker(
        runtime=SimpleNamespace(run_chat_request=run), request=request()
    )
    results = []
    worker.cancelled.connect(results.append)
    worker.run()
    assert results[0].status == "cancelled" and results[0].usage["total_tokens"] == 37


def test_ledger_retains_stream_usage_and_allows_resumed_task_calls():
    ledger = AgentRunLedger()

    def invoke(call):
        call.on_usage(LLMUsage(30, 7, 37))
        return LLMInvokeResponse("ok", "p", "m")

    call = LLMInvokeRequest("p", "agent", "system", "task", max_tokens=20)
    ledger.invoke(SimpleNamespace(invoke=invoke), call)
    assert ledger.usage()["total_tokens"] == 37
    resumed = AgentRunLedger(previous=ledger.usage())
    resumed.invoke(SimpleNamespace(invoke=invoke), call)
    assert resumed.usage()["llm_calls"] == 2
    assert resumed.usage()["total_tokens"] == 74
    unknown = AgentRunLedger()
    unknown.invoke(
        SimpleNamespace(invoke=lambda _: LLMInvokeResponse("ok", "p", "m")), call
    )
    assert unknown.usage()["total_tokens"] is None
    assert unknown.usage()["usage_complete"] is False


def test_ledger_does_not_cap_call_count_or_response_tokens():
    call = LLMInvokeRequest("p", "agent", "system", "task", max_tokens=2_000_000)
    ledger = AgentRunLedger()
    calls = []
    def invoke(actual):
        calls.append(actual)
        return LLMInvokeResponse("ok", "p", "m", usage=LLMUsage(1, 1, 2))
    for _ in range(12):
        ledger.invoke(SimpleNamespace(invoke=invoke), call)
    assert len(calls) == ledger.usage()["llm_calls"] == 12
    assert all(row.max_tokens == 2_000_000 for row in calls)
    assert ledger.usage()["total_tokens"] == 24


def test_ledger_usage_callback_emits_cumulative_turn_and_preserves_partial_error():
    snapshots = []
    ledger = AgentRunLedger(usage_callback=snapshots.append)

    def invoke(request):
        request.on_usage(LLMUsage(30, 7, 37))
        raise RuntimeError("provider disconnected")

    with pytest.raises(RuntimeError, match="provider disconnected"):
        ledger.invoke(
            SimpleNamespace(invoke=invoke),
            LLMInvokeRequest("p", "agent", "system", "task"),
        )
    assert snapshots
    assert snapshots[-1]["scope"] == "turn"
    assert snapshots[-1]["total_tokens"] == 37


def _image_request(paths, *, granted=True):
    return request(
        attachment_context=AgentAttachmentContext(
            mode="text_with_images",
            allow_images=True,
            artifact_consent_granted=granted,
            image_refs=tuple(
                {"id": str(index), "path": str(path)}
                for index, path in enumerate(paths)
            ),
        )
    )


def test_approved_images_reach_provider_as_frozen_pixels_and_temp_is_removed(
    provider, tmp_path
):
    paths = [tmp_path / "red.png", tmp_path / "blue.png"]
    for path, color in zip(paths, ["red", "blue"]):
        Image.new("RGB", (32, 20), color).save(path)
    seen = []

    def invoke(call):
        assert call.preserve_image_resolution is True
        target = Path(call.image_path)
        seen.append(target)
        with Image.open(target) as sheet:
            assert sheet.getpixel((0, 24)) == (255, 0, 0)
            assert sheet.getpixel((1024, 24)) == (0, 0, 255)
        assert str(tmp_path) not in call.user_prompt
        return LLMInvokeResponse('{"answer":"Вижу два изображения"}', "p", "m")

    provider[0].invoke = invoke
    result = llm_bridge.run_agent_llm_chat_request(
        _image_request(paths), settings_manager=None
    )
    assert result.status == "completed"
    assert len(result.diagnostics["delivered_images"]["items"]) == 2
    assert seen and not seen[0].exists()


def test_denied_images_are_not_read_and_bad_approved_image_blocks(provider, tmp_path):
    path = tmp_path / "does-not-exist.png"
    result = llm_bridge.run_agent_llm_chat_request(
        _image_request([path], granted=False), settings_manager=None
    )
    assert result.status == "completed" and provider[1][0].image_path is None
    assert provider[1][0].preserve_image_resolution is False
    result = llm_bridge.run_agent_llm_chat_request(
        _image_request([path]), settings_manager=None
    )
    assert (
        result.status == "blocked"
        and result.diagnostics["code"] == "agent.image_unreadable"
    )
    assert len(provider[1]) == 1


@pytest.mark.parametrize("image_count,expected", [(0, None), (1, (1407, 792)), (2, (2048, 2048))])
def test_bridge_geometry_survives_real_api_encoding_boundary(provider, tmp_path, image_count, expected):
    from llm.core.lite_runtime import LiteLLMRuntime

    paths = []
    for index in range(image_count):
        path = tmp_path / f"source-{index}.png"
        Image.new("RGB", (1407, 792), "orange").save(path)
        paths.append(path)
    profile = LLMProfile("unit-profile", "Unit API", "direct", "unit-model")
    runtime = LiteLLMRuntime(SimpleNamespace(get_api_key=lambda _: "test-only-key"),
                             SimpleNamespace(append_response=lambda **_: None))
    encoded_sizes, calls = [], []

    async def completion(kwargs, **_ignored):
        content = kwargs["messages"][-1]["content"]
        images = [part["image_url"] for part in content if isinstance(part, dict) and part.get("type") == "image_url"]
        if expected is None:
            assert not images
        else:
            assert len(images) == 1 and images[0]["detail"] == "high"
            with Image.open(BytesIO(b64decode(images[0]["url"].split(",", 1)[1]))) as delivered:
                encoded_sizes.append(delivered.size)
                assert delivered.size == expected
        return {"choices": [{"message": {"content": '{"answer":"Готово"}'}}],
                "_hidden_params": {"response_cost": 0}}

    runtime._stream_completion = completion

    def invoke(call):
        calls.append(call)
        assert call.preserve_image_resolution is bool(call.image_path)
        # Exercise the existing encoding owner, stopping at a local completion
        # double; no provider connection, governed request or model is invoked.
        return asyncio.run(runtime._ainvoke_prepared(call, profile, "unit-model", api_key="test-only-key"))

    provider[0].invoke = invoke
    result = llm_bridge.run_agent_llm_chat_request(_image_request(paths), settings_manager=None)
    assert result.status == "completed", result
    assert len(calls) == 1
    assert encoded_sizes == ([] if expected is None else [expected])
    assert calls[0].image_path is None or not Path(calls[0].image_path).exists()


def test_image_change_and_failure_cannot_reuse_a_temporary_payload(tmp_path):
    path = tmp_path / "frame.png"
    Image.new("RGB", (4, 4), "red").save(path)
    first = _image_request([path])
    with pytest.raises(RuntimeError):
        with prepare_image_payload(first) as (temp, manifest):
            assert Path(temp).exists()
            raise RuntimeError("provider failed")
    assert not Path(temp).exists()
    Image.new("RGB", (4, 4), "blue").save(path)
    data = first.as_dict()["attachment_context"]
    data["image_refs"][0]["expected_sha256"] = manifest["items"][0]["sha256"]
    with pytest.raises(AgentImageError, match="image_changed"):
        with prepare_image_payload(replace(first, attachment_context=data)):
            pytest.fail("Changed frame was admitted")


def test_task_state_requires_matching_confirmation_and_preserves_constraints(tmp_path):
    state = AgentTaskState()
    original = request(context_snapshot={"payload": {"project_path": "one.screph"}})
    state.begin(original, {})
    state.observe(
        AgentChatResult(
            original.request_id,
            original.session_id,
            "completed",
            proposed_actions=({"action_id": "prepared"},),
            diagnostics={"code": "agent.tool_action_prepared"},
            usage={"llm_calls": 2, "total_tokens": 53, "usage_complete": True},
        )
    )
    applied = ActionResult(
        ActionStatus.APPLIED,
        "canvas.delete_elements",
        "canvas",
        output_payload={
            "operation": "delete",
            "count": 10000,
            "undo_available": True,
            "element_ids": ["old-subject"] * 10000,
            "query_ref": "expired-query",
            "preview_token": "executable-preview",
            "revert_token": {"token": "executable-revert"},
        },
    )
    assert not state.decide("other-task", decision="approved", result=applied)
    assert state.decide("prepared", decision="approved", result=applied)
    resumed = state.resume(replace(original, request_id="request-2", text="clipped"))
    assert resumed.text == original.text
    assert resumed.metadata["previous_run_usage"]["llm_calls"] == 2
    assert resumed.metadata["task_memory"]["decisions"][0]["status"] == "applied"
    assert resumed.metadata["task_memory"]["decisions"][0]["output"] == {
        "operation": "delete",
        "count": 10000,
        "undo_available": True,
        "element_count": 10000,
    }
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="memory")
    store.write_task_memory(state.snapshot())
    state.cancel()
    store.write_task_memory(state.snapshot())
    assert store.load_task_memory()["phase"] == "cancelled"
    assert AgentTaskState().phase == "idle"
