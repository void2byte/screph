"""Exercise the real SDK loop, persistence and native tools with no model traffic."""

from dataclasses import replace
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ai_agent.backends.openhands.backend import OpenHandsBackend
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.tool_session import ToolExecution
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.store import ConversationStore
from llm.core.catalog import LLMModelCatalogService
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from tests.settings_test_double import SettingsPatchTestDouble


class Settings(SettingsPatchTestDouble):
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, **_):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


@pytest.fixture
def session(tmp_path, monkeypatch):
    import llm.core.profiles as profiles
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary

    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "skill-home"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: ([], [], [], "codex"))

    settings = Settings()
    monkeypatch.setattr(profiles, "read_profile_secret", lambda *_: "secret-test-never-persist")
    monkeypatch.setattr(LLMModelCatalogService, "list_models", lambda *_: [])
    usage_events = []
    monkeypatch.setattr("ai_agent.backends.openhands.backend.record_openhands_usage",
                        lambda *args, **kwargs: usage_events.append((args, kwargs)))
    service = LLMProfileService(settings)
    service.save_profile(LLMProfile(id="api", label="API", kind="direct", model="openai/gpt-4o", retry_count=0))
    service.set_role_selection("agent", "api", "openai/gpt-4o")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    binding = ConversationStore(store)
    binding.select("openhands", "openai/gpt-4o", profile_id="api")
    request = build_workspace_chat_request(store, text="Inspect the canvas", invocation_context={}, context_snapshot={})
    return SimpleNamespace(settings=settings, service=service, store=store, binding=binding,
                           request=request, runtime=SimpleNamespace(settings_manager=settings), usage_events=usage_events)


@pytest.fixture
def completions(monkeypatch):
    from runtime.agent_hosts.openhands.sdk import load_core_primitives
    load_core_primitives()
    from openhands.sdk.llm import LLM
    from openhands.sdk.llm.llm_response import LLMResponse
    from litellm.types.utils import ModelResponse, ModelResponseStream, StreamingChoices, Delta

    def forbidden(*_, **__):
        pytest.fail("A test attempted an actual model call")

    monkeypatch.setattr(LLM, "completion", forbidden)
    monkeypatch.setattr(LLM, "responses", forbidden)
    monkeypatch.setattr("openhands.sdk.conversation.impl.local_conversation.load_available_plugins", forbidden)
    monkeypatch.setattr("openhands.sdk.conversation.impl.local_conversation.register_file_agents", forbidden)
    calls, replies = [], []

    def complete(llm, messages, tools, on_token, call_context=None):
        calls.append({"model": llm.model, "messages": messages, "tools": tools,
                      "max_output_tokens": llm.max_output_tokens})
        reply = replies.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        llm.metrics.add_token_usage(prompt_tokens=10, completion_tokens=2, cache_read_tokens=0,
                                   cache_write_tokens=0, context_window=128000, response_id=str(uuid4()))
        if on_token:
            on_token(ModelResponseStream(choices=[StreamingChoices(delta=Delta(content="stream"))]))
        return LLMResponse(message=reply, metrics=llm.metrics.get_snapshot(), raw_response=ModelResponse(id=str(uuid4()), choices=[]))

    monkeypatch.setattr("openhands.sdk.agent.agent.make_llm_completion", complete)
    return calls, replies


def message(text):
    from openhands.sdk.llm import Message, TextContent
    return Message(role="assistant", content=[TextContent(text=text)])


def call(*tools):
    from openhands.sdk.llm import Message
    from openhands.sdk.llm.message import MessageToolCall
    return Message(role="assistant", content=[], tool_calls=[MessageToolCall(
        id=str(uuid4()), name=name, arguments=json.dumps(arguments), origin="completion",
    ) for name, arguments in tools])


def test_native_history_model_switch_stream_and_usage(session, completions):
    calls, replies = completions
    replies.extend([message("first answer"), message("second answer")])
    deltas = []
    first = OpenHandsBackend().run(session.request, runtime=session.runtime, stream_delta_callback=deltas.append)
    assert first.status == "completed", first
    session.binding.select("openhands", "openai/gpt-4o-mini", profile_id="api")
    request = replace(session.request, text="Continue", request_id="second", backend_context=session.binding.execution_context())
    second = OpenHandsBackend().run(request, runtime=session.runtime)
    assert second.status == "completed", second
    assert first.answer == "first answer" and second.answer == "second answer"
    assert deltas == ["stream"]
    assert calls[0]["model"] == "openai/gpt-4o" and calls[1]["model"] == "openai/gpt-4o-mini"
    assert "first answer" in json.dumps([m.model_dump() for m in calls[1]["messages"]])
    assert first.metadata["native_thread_id"] == second.metadata["native_thread_id"]
    assert first.usage["total_tokens"] == second.usage["total_tokens"] == 12
    assert len(session.usage_events) == 2
    assert {tool.name for tool in calls[0]["tools"]} == {"screph_catalog", "screph_call", "screph_skills", "task_tracker", "finish", "think"}
    persisted = "\n".join(path.read_text(encoding="utf-8") for path in session.store.paths.session_dir.rglob("*.json"))
    assert "secret-test-never-persist" not in persisted
    assert "first answer" in persisted


def test_saved_project_relocation_keeps_native_history_but_rejects_foreign_project(session, completions, tmp_path):
    calls, replies = completions
    replies.extend([message("before save"), message("after save")])
    first = OpenHandsBackend().run(session.request, runtime=session.runtime)
    assert first.status == "completed", first
    old_scope = session.binding.read()["scope"]
    saved_path = str(tmp_path / "project" / "SCREPH_SOURCE_PROJECT" / "project.json")
    from pathlib import Path
    Path(saved_path).parent.mkdir(parents=True)
    Path(saved_path).write_text("{}", encoding="utf-8")
    session.binding.accept_project_save("", saved_path)
    request = replace(session.request, request_id="after-save", text="Continue after saving",
                      context_snapshot={"payload": {"project_path": saved_path}},
                      backend_context=session.binding.execution_context())
    resumed = OpenHandsBackend().run(request, runtime=session.runtime)
    assert resumed.status == "completed", resumed
    assert resumed.metadata["native_thread_id"] == first.metadata["native_thread_id"]
    assert session.binding.read()["scope"] == old_scope
    assert session.binding.read()["project_path"] == saved_path
    assert "before save" in json.dumps([m.model_dump() for m in calls[1]["messages"]])
    foreign = OpenHandsBackend().run(replace(request, context_snapshot={"payload": {"project_path": "foreign"}}),
                                    runtime=session.runtime)
    assert foreign.status == "blocked"
    assert foreign.diagnostics["code"] == "conversation_scope_changed"
    assert len(calls) == 2


def test_ambient_vision_tool_is_not_advertised_or_executable_on_resume(session, completions, monkeypatch):
    from openhands.sdk.llm import LLM

    monkeypatch.setattr(LLM, "vision_is_active", lambda _: False)
    monkeypatch.setattr("openhands.sdk.tool.builtins.vision_inspect._candidate_vision_profiles",
                        lambda: ["ambient-profile-must-not-leak"])
    monkeypatch.setattr("openhands.sdk.tool.builtins.vision_inspect.VisionInspectExecutor.__call__",
                        lambda *_: pytest.fail("Ambient vision provider was invoked"))
    calls, replies = completions
    replies.extend([message("first"), call(("inspect_image_with_vision", {"image_index": 0, "question": "inspect"})),
                    message("second")])
    first = OpenHandsBackend().run(session.request, runtime=session.runtime)
    assert first.status == "completed", first
    second = OpenHandsBackend().run(replace(session.request, request_id="resume"), runtime=session.runtime)
    # The SDK reports an AgentError for a forged call to an unavailable tool.
    # It must not execute the ambient provider or publish a successful answer.
    assert second.status == "failed", second
    assert second.diagnostics["code"] == "native_turn_failed"
    for row in calls:
        assert {tool.name for tool in row["tools"]} == {"screph_catalog", "screph_call", "screph_skills", "task_tracker", "finish", "think"}
        assert "ambient-profile-must-not-leak" not in json.dumps([m.model_dump() for m in row["messages"]])


def test_changing_direct_provider_cannot_forward_native_history(session, completions):
    calls, replies = completions
    replies.append(message("private history"))
    assert OpenHandsBackend().run(session.request, runtime=session.runtime).status == "completed"
    session.binding.select("openhands", "anthropic/claude-sonnet-4-5", profile_id="api")
    changed = replace(session.request, backend_context=session.binding.execution_context())
    blocked = OpenHandsBackend().run(changed, runtime=session.runtime)
    assert blocked.diagnostics["code"] == "conversation_scope_changed"
    assert len(calls) == 1


def test_proposal_stops_batch_and_rebinds_tools_on_resume(session, completions):
    calls, replies = completions
    applied = []

    def prepare(name, args):
        applied.append((name, args))
        return ToolExecution({"message": "Review changes", "status": "preview"}, proposed_actions=({"action_id": "review-1"},))

    dispatcher = SimpleNamespace(catalog=[{"name": "canvas.rename", "input_schema": {"type": "object"}}], invoke=prepare)
    replies.extend([call(("screph_catalog", {})), call(
        ("screph_call", {"name": "canvas.rename", "arguments": {"id": "one"}}),
        ("screph_call", {"name": "canvas.rename", "arguments": {"id": "two"}}),
    )])
    result = OpenHandsBackend().run(session.request, runtime=session.runtime, tool_dispatcher=dispatcher)
    assert result.status == "awaiting_confirmation", result
    assert result.proposed_actions == ({"action_id": "review-1"},)
    assert applied == [("canvas.rename", {"id": "one"})]
    old_executor = next(tool.executor for tool in calls[0]["tools"] if tool.name == "screph_call")
    from ai_agent.backends.openhands.tools import CallAction
    assert old_executor(CallAction(name="canvas.rename", arguments={}),
                        SimpleNamespace(id=result.metadata["native_thread_id"])).is_error
    new_dispatcher = SimpleNamespace(catalog=[{"name": "canvas.inspect", "input_schema": {"type": "object"}}],
        invoke=lambda name, args: ToolExecution({"status": "read", "value": "fresh owner state"}))
    replies.extend([call(("screph_call", {"name": "canvas.inspect", "arguments": {}})), message("confirmed result")])
    followup = replace(session.request, request_id="after-review", metadata={**session.request.metadata,
        "task_memory": {"decisions": [{"action_id": "review-1", "status": "applied"}]}})
    completed = OpenHandsBackend().run(followup, runtime=session.runtime, tool_dispatcher=new_dispatcher)
    assert completed.status == "completed", completed
    assert "fresh owner state" in json.dumps([m.model_dump() for m in calls[-1]["messages"]])


def test_cancelled_or_failed_turn_never_returns_old_answer(session, completions):
    calls, replies = completions
    replies.append(message("old successful answer"))
    assert OpenHandsBackend().run(session.request, runtime=session.runtime).status == "completed"
    replies.append(RuntimeError("provider failure must not enter the application result"))
    failure = OpenHandsBackend().run(replace(session.request, request_id="failed"), runtime=session.runtime)
    assert failure.status == "failed"
    assert "old successful answer" not in failure.answer
    assert "provider failure" not in str(failure.as_dict())
    stop = []
    replies.append(lambda: (stop.append(True), call(("screph_call", {"name": "canvas.rename", "arguments": {}})))[1])
    dispatched = []
    dispatcher = SimpleNamespace(catalog=[{"name": "canvas.rename"}], invoke=lambda *args: dispatched.append(args))
    cancelled = OpenHandsBackend().run(replace(session.request, request_id="cancel"), runtime=session.runtime,
                                       should_stop=lambda: bool(stop), tool_dispatcher=dispatcher)
    assert cancelled.status == "cancelled", cancelled
    assert not dispatched and not cancelled.proposed_actions


def test_scope_change_or_missing_history_never_silently_starts_over(session, completions):
    calls, replies = completions
    replies.append(message("persistent answer"))
    assert OpenHandsBackend().run(session.request, runtime=session.runtime).status == "completed"
    changed = replace(session.request, context_snapshot={"payload": {"project_path": "another-project"}})
    blocked = OpenHandsBackend().run(changed, runtime=session.runtime)
    assert blocked.diagnostics["code"] == "conversation_scope_changed"
    from openhands.sdk.conversation.state import BASE_STATE
    next(session.store.paths.session_dir.rglob(BASE_STATE)).unlink()
    missing = OpenHandsBackend().run(session.request, runtime=session.runtime)
    assert missing.diagnostics["code"] == "native_history_missing"
    assert len(calls) == 1


def test_chatgpt_account_is_not_forwarded_to_openhands(session, completions):
    session.service.save_profile(LLMProfile(id="account", label="Account", kind="chatgpt", model="model"))
    session.binding.select("openhands", "model", profile_id="account")
    result = OpenHandsBackend().run(replace(session.request, backend_context=session.binding.execution_context()), runtime=session.runtime)
    assert result.diagnostics["code"] == "chatgpt_unsupported"
    assert not completions[0]


def test_execution_policy_blocks_before_sdk_or_network(session, monkeypatch):
    from llm.core.execution_policy import install_execution_policy, remove_execution_policy

    class Policy:
        def require_metered_execution(self, surface):
            assert surface == "agent.openhands"
            raise PermissionError("unmetered loop")

    policy = Policy()
    install_execution_policy(policy)
    try:
        monkeypatch.setattr("ai_agent.backends.openhands.backend.load_core_primitives", lambda: pytest.fail("SDK loaded"))
        with pytest.raises(PermissionError, match="unmetered"):
            OpenHandsBackend().run(session.request, runtime=session.runtime)
    finally:
        remove_execution_policy(policy)


def test_images_require_native_retention_and_remain_in_native_history(session, completions, tmp_path):
    from PIL import Image

    image_path = tmp_path / "frame.png"
    Image.new("RGB", (16, 12), "blue").save(image_path)
    attachment = {"mode": "text_with_images", "allow_images": True,
        "require_artifact_consent": True, "artifact_consent_granted": True,
        "image_refs": [{"id": "frame", "path": str(image_path)}],
        "metadata": {"attachment_retention_mode": "metadata_only"}}
    request = replace(session.request, attachment_context=attachment,
                      metadata={**session.request.metadata, "payload_mode": "text_with_images"})
    blocked = OpenHandsBackend().run(request, runtime=session.runtime)
    assert blocked.diagnostics["code"] == "native_image_retention_required"
    assert not completions[0]
    attachment["metadata"]["attachment_retention_mode"] = "full_project_artifacts"
    completions[1].extend([message("image received"), message("image remembered")])
    first = OpenHandsBackend().run(request, runtime=session.runtime)
    assert first.status == "completed", first.diagnostics
    assert first.diagnostics["delivered_images"]["items"][0]["id"] == "frame"
    followup = replace(request, request_id="followup", attachment_context={**attachment, "image_refs": []})
    second = OpenHandsBackend().run(followup, runtime=session.runtime)
    assert second.status == "completed", second.diagnostics
    assert any(m.contains_image for m in completions[0][1]["messages"])
    assert session.binding.read()["native_has_images"] is True

    for changes, code in [
        ({"allow_images": False}, "native_image_consent_required"),
        ({"artifact_consent_granted": False}, "native_image_consent_required"),
        ({"mode": "text_only"}, "native_image_consent_required"),
        ({"metadata": {"attachment_retention_mode": "metadata_only"}}, "native_image_retention_required"),
    ]:
        denied = OpenHandsBackend().run(replace(followup, attachment_context={**attachment, "image_refs": [], **changes}),
                                        runtime=session.runtime)
        assert denied.diagnostics["code"] == code
    denied = OpenHandsBackend().run(replace(followup, metadata={**followup.metadata, "payload_mode": "text_only"}), runtime=session.runtime)
    assert denied.diagnostics["code"] == "native_image_consent_required"
    session.binding.select("openhands", "openai/gpt-3.5-turbo", profile_id="api")
    denied = OpenHandsBackend().run(replace(followup, backend_context=session.binding.execution_context()), runtime=session.runtime)
    assert denied.diagnostics["code"] == "unsupported_modality"
    assert len(completions[0]) == 2


def test_unknown_native_image_history_is_not_assumed_safe(session, completions):
    completions[1].append(message("old history"))
    assert OpenHandsBackend().run(session.request, runtime=session.runtime).status == "completed"
    row = session.binding.read()
    del row["native_has_images"]
    session.binding.write(row)
    denied = OpenHandsBackend().run(session.request, runtime=session.runtime)
    assert denied.diagnostics["code"] == "native_history_policy_unknown"
    assert len(completions[0]) == 1


def test_separate_conversations_cannot_borrow_application_tools():
    from ai_agent.backends.openhands.tools import application_tool_lease, CallTool, CallAction
    from ai_agent.tools.service import AgentApplicationToolService
    from ai_agent.chat.artifact_consent import build_artifact_policy

    def service(value):
        return AgentApplicationToolService(SimpleNamespace(catalog=[{"name": "read"}],
            invoke=lambda *_: ToolExecution({"owner": value})), policy=build_artifact_policy(None))

    first_id, second_id = uuid4(), uuid4()
    first, second = service("first"), service("second")
    with application_tool_lease(first_id, first), application_tool_lease(second_id, second):
        tool = CallTool.create(SimpleNamespace(id=first_id))[0]
        action = CallAction(name="read", arguments={})
        assert tool.executor(action, SimpleNamespace(id=second_id)).is_error
        assert not tool.executor(action, SimpleNamespace(id=first_id)).is_error
        assert first.calls == 1 and second.calls == 0
        with pytest.raises(ValueError, match="already running"):
            with application_tool_lease(first_id, second):
                pass
    with application_tool_lease(first_id, second):
        assert tool.executor(action, SimpleNamespace(id=first_id)).is_error


def test_native_loop_uses_sdk_defaults_without_task_deadline(session, completions, monkeypatch):
    import ai_agent.backends.openhands.backend as backend

    calls, replies = completions
    replies.extend([call(("think", {"thought": f"Plan step {index}"})) for index in range(33)])
    replies.append(message("Task completed after the earlier Screph iteration cap"))
    conversation_types = []
    original = backend.scoped_local_conversation_class

    def capture(base):
        scoped = original(base)

        class ObservedConversation(scoped):
            def __init__(self, **kwargs):
                assert "max_iteration_per_run" not in kwargs
                from openhands.sdk.context.condenser import LLMSummarizingCondenser
                assert kwargs["agent"].condenser.max_size == LLMSummarizingCondenser.model_fields["max_size"].default
                super().__init__(**kwargs)
                conversation_types.append(self.max_iteration_per_run)

        return ObservedConversation

    monkeypatch.setattr(backend, "scoped_local_conversation_class", capture)
    times = iter((0.0, 601.0, 1202.0, 1803.0))
    monkeypatch.setattr(backend, "time", SimpleNamespace(monotonic=lambda: next(times)))
    result = OpenHandsBackend().run(session.request, runtime=session.runtime)

    assert result.status == "completed", result
    assert len(calls) == 34
    assert conversation_types == [500]
    assert all(item["max_output_tokens"] is None for item in calls)


def test_native_answer_above_previous_local_output_cap_is_preserved(session, completions):
    _, replies = completions
    answer = "x" * (4 * 1024 * 1024 + 1)
    replies.append(message(answer))

    result = OpenHandsBackend().run(session.request, runtime=session.runtime)

    assert result.status == "completed", result.diagnostics
    assert result.answer == answer
