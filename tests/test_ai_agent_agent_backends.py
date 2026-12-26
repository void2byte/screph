"""Native history, tool review and backend selection through real local seams."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace

import httpx
import pytest

from ai_agent.backends.codex.backend import CodexBackend
from ai_agent.chat.artifact_consent import build_artifact_policy
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.application_guidance import CV_AUTHORING_GUIDANCE
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.tool_session import ToolExecution
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.store import ConversationStore
from ai_agent.tools.mcp_server import ApplicationMcpServer
from ai_agent.tools.service import AgentApplicationToolService
from runtime.agent_hosts.codex.client import CodexClient
from test_codex_shared_host import host_factory, start, turn


@pytest.fixture(autouse=True)
def isolated_skill_catalog(monkeypatch, tmp_path):
    """Backend fixtures must not discover or mutate the operator's skills."""
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "skill-home"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: ([], [], [], "codex"))


def test_official_mcp_session_uses_owner_catalog_and_pauses_at_proposal():
    class Dispatcher:
        catalog = [{"name": "canvas.rename", "input_schema": {"type": "object"},
                    "description": "api_key=catalog-example"}]
        calls = []
        def invoke(self, name, arguments):
            self.calls.append((name, arguments))
            return ToolExecution({"status": "preview", "message": "Review this proposal"},
                                 proposed_actions=({"action_id": "proposal-1"},))

    dispatcher = Dispatcher()
    service = AgentApplicationToolService(dispatcher, policy=build_artifact_policy(None))
    with ApplicationMcpServer(service) as portal:
        assert httpx.post(portal.config["url"], json={}, trust_env=False).status_code == 403

        async def exercise():
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            async with httpx.AsyncClient(headers=portal.config["http_headers"], trust_env=False) as http:
                async with streamable_http_client(portal.config["url"], http_client=http) as (read, write):
                    async with ClientSession(read, write) as session:
                        initialized = await session.initialize()
                        assert CV_AUTHORING_GUIDANCE in initialized.instructions
                        catalog = await session.call_tool("screph_catalog", {})
                        assert json.loads(catalog.content[0].text)["tools"][0]["name"] == "canvas.rename"
                        assert json.loads(catalog.content[0].text)["tools"] == dispatcher.catalog
                        first = await session.call_tool("screph_call", {"name": "canvas.rename", "arguments": {"id": "element-1"}})
                        assert not first.is_error
                        second = await session.call_tool("screph_call", {"name": "canvas.rename", "arguments": {"id": "element-2"}})
                        assert second.is_error
                        assert (await session.call_tool("screph_catalog", {})).is_error

        asyncio.run(exercise())
    assert dispatcher.calls == [("canvas.rename", {"id": "element-1"})]
    assert service.proposals == ({"action_id": "proposal-1"},)


def test_native_tool_text_preserves_frame_values_and_local_paths():
    payload = {"status": "applied", "output": {"frame": 42, "api_key": "example", "path": r"C:\demo\file"}}
    dispatcher = SimpleNamespace(catalog=[{"name": "read"}], invoke=lambda *_: ToolExecution(payload))
    service = AgentApplicationToolService(dispatcher, policy=build_artifact_policy(None))
    assert service.call("read", {}) == payload
    result = service.call_content("read", {})
    assert len(result.content) == 1
    assert json.loads(result.content[0]["text"]) == payload


def test_catalog_lease_revocation_applies_to_all_reads():
    from ai_agent.chat.tool_session import ToolCallCancelled

    stopped = []
    service = AgentApplicationToolService(SimpleNamespace(catalog=[{"name": "read"}]),
        policy=build_artifact_policy(None), should_stop=lambda: bool(stopped))
    assert service.describe_catalog()["tools"][0]["name"] == "read"
    stopped.append(True)
    with pytest.raises(ToolCallCancelled):
        service.describe_catalog()
    stopped.clear()
    service.close()
    with pytest.raises(ToolCallCancelled):
        service.describe_catalog()


def test_stale_domain_tool_returns_recoverable_result_without_dispatch():
    calls = []
    def invoke(name, arguments):
        calls.append(name)
        if name == "agent.use_competence":
            return ToolExecution({"status": "applied"}, catalog=(
                {"name": "canvas.create_regions"}, {"name": "agent.use_competence"}))
        return ToolExecution({"status": "preview"}, proposed_actions=({"action_id": "p"},))

    service = AgentApplicationToolService(SimpleNamespace(
        catalog=[{"name": "cv.inspect_workflow"}, {"name": "agent.use_competence"}], invoke=invoke),
        policy=build_artifact_policy(None))
    result = service.call_content("canvas.create_regions", {"private_value": "do-not-echo"})
    payload = json.loads(result.content[0]["text"])
    assert payload["error_code"] == "agent.tool_not_allowed"
    assert "agent.use_competence" in payload["message"]
    assert "do-not-echo" not in result.content[0]["text"]
    assert calls == []
    service.call("agent.use_competence", {"competence": "canvas"})
    assert service.call("canvas.create_regions", {})["status"] == "preview"
    assert calls == ["agent.use_competence", "canvas.create_regions"]
    from ai_agent.chat.tool_session import ToolCallCancelled
    with pytest.raises(ToolCallCancelled):
        service.call("cv.inspect_workflow", {})


def test_codex_image_history_is_checked_before_resuming_native_thread(host_factory, tmp_path, monkeypatch):
    from PIL import Image
    import llm.core.chatgpt as account_module
    import ai_agent.backends.codex.backend as backend_module

    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    model = SimpleNamespace(id="fixture", default=True, modalities=("text", "image"))
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_: SimpleNamespace(
        email="fixture@example.invalid", models=(model,)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend_module, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    binding = ConversationStore(store)
    binding.select("codex", "fixture")
    image = tmp_path / "private-frame.png"
    Image.new("RGB", (16, 12), "blue").save(image)
    request = build_workspace_chat_request(store, text="Inspect", invocation_context={}, context_snapshot={})
    attachment = {"mode": "text_with_images", "allow_images": True,
        "require_artifact_consent": True, "artifact_consent_granted": True,
        "image_refs": [{"id": "frame", "path": str(image)}],
        "metadata": {"attachment_retention_mode": "full_project_artifacts"}}
    request = replace(request, attachment_context=attachment,
                      metadata={**request.metadata, "payload_mode": "text_with_images"})
    runtime = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default))
    first = CodexBackend().run(request, runtime=runtime)
    assert first.status == "completed", first
    assert binding.read()["native_has_images"] is True
    from hashlib import sha256
    from ai_agent.chat.task_state import AgentTaskState

    manifest = first.diagnostics["delivered_images"]
    assert manifest["items"][0]["sha256"] == sha256(image.read_bytes()).hexdigest()
    state = AgentTaskState()
    state.begin(request, {})
    state.observe(first)
    assert state.image_digests == {"frame": sha256(image.read_bytes()).hexdigest()}
    monkeypatch.setattr(backend_module, "connect", lambda **_: pytest.fail("Revoked image history reached the native host"))
    for changes, code in [
        ({"allow_images": False}, "native_image_consent_required"),
        ({"artifact_consent_granted": False}, "native_image_consent_required"),
        ({"metadata": {"attachment_retention_mode": "metadata_only"}}, "native_image_retention_required"),
    ]:
        denied = CodexBackend().run(replace(request, attachment_context={**attachment, "image_refs": [], **changes}), runtime=runtime)
        assert denied.diagnostics["code"] == code
        assert not denied.diagnostics["delivered_images"]
    model.modalities = ("text",)
    denied = CodexBackend().run(replace(request, attachment_context={**attachment, "image_refs": []}), runtime=runtime)
    assert denied.diagnostics["code"] == "unsupported_modality"


def test_the_chosen_depth_reaches_the_next_turn_of_the_same_dialogue(host_factory, tmp_path, monkeypatch):
    import llm.core.chatgpt as account_module
    import ai_agent.backends.codex.backend as backend_module

    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    model = account_module.ChatGPTModel("fixture", "Fixture", ("text",), True, ("low", "high"), "low")
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_:
                              SimpleNamespace(email="fixture@example.invalid", models=(model,)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend_module, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "fixture")
    request = build_workspace_chat_request(store, text="Explain", invocation_context={}, context_snapshot={})
    chosen = {}
    runtime = SimpleNamespace(settings_manager=SimpleNamespace(
        get_setting=lambda key, default=None, **_: chosen.get(key, default)))
    threads = set()
    for number, depth in enumerate((None, "high", "beyond")):
        if depth:
            chosen["ai_agent.agent.codex_reasoning_effort"] = depth
        result = CodexBackend().run(replace(request, request_id=f"turn-{number}"), runtime=runtime)
        assert result.status == "completed", result
        threads.add(result.metadata["native_thread_id"])
    turns = [row["params"] for row in host.rpc.request("fixture/inspect")["requests"] if row["method"] == "turn/start"]
    assert len(threads) == 1 and [turn["effort"] for turn in turns] == ["low", "high", "low"]


def test_native_backend_resumes_own_chat_while_code_keeps_running(host_factory, tmp_path, monkeypatch):
    import llm.core.chatgpt as account_module
    import ai_agent.backends.codex.backend as backend_module

    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_: SimpleNamespace(
        email="fixture@example.invalid", models=(SimpleNamespace(id="fixture", default=True, modalities=("text",)),)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend_module, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    binding = ConversationStore(store)
    binding.select("codex", "fixture")
    request = build_workspace_chat_request(store, text="Explain", invocation_context={}, context_snapshot={})
    assert "backend_context" not in request.as_dict()
    runtime = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default))
    deltas = []
    with CodexClient(host, "coding") as code:
        ctid = start(code, tmp_path)
        turn(code, ctid)
        first = CodexBackend().run(request, runtime=runtime, stream_delta_callback=deltas.append)
        second = CodexBackend().run(replace(request, request_id="followup"), runtime=runtime)
        assert first.status == second.status == "completed"
        assert first.answer == second.answer == "Native answer"
        assert deltas == ["Native answer"]
        assert first.metadata["native_thread_id"] == second.metadata["native_thread_id"] == binding.read()["native_thread_id"]
        assert first.metadata["native_turn_id"] != second.metadata["native_turn_id"]
        assert code.running and len(host_factory[1]) == 1
        methods = [row["method"] for row in host.rpc.request("fixture/inspect")["requests"]]
        assert "thread/resume" in methods
        prepared = []
        def prepare(name, arguments):
            prepared.append((name, arguments))
            return ToolExecution({"status": "preview", "message": "Review the prepared change"},
                                 proposed_actions=({"action_id": "rename-preview", "kind": "canvas.rename"},))
        dispatcher = SimpleNamespace(catalog=[{"name": "canvas.rename", "input_schema": {"type": "object"}}], invoke=prepare)
        preview = CodexBackend().run(replace(request, request_id="proposal-turn", text="prepare change"), runtime=runtime,
                                     tool_dispatcher=dispatcher)
        assert preview.status == "awaiting_confirmation", preview
        assert preview.proposed_actions[0]["action_id"] == "rename-preview"
        assert prepared == [("canvas.rename", {"id": "element-1"})]
        assert code.running
        saved = str(tmp_path / "saved" / "project.json")
        from pathlib import Path
        Path(saved).parent.mkdir(parents=True)
        Path(saved).write_text("{}", encoding="utf-8")
        binding.accept_project_save("", saved)
        saved_request = replace(request, request_id="after-save", context_snapshot={"payload": {"project_path": saved}})
        after_save = CodexBackend().run(saved_request, runtime=runtime)
        assert after_save.status == "completed", after_save
        assert after_save.metadata["native_thread_id"] == first.metadata["native_thread_id"]
        with pytest.raises(ValueError, match="another project"):
            binding.project_scope_path("")
        account.require_account = lambda **_: SimpleNamespace(email="changed@example.invalid", models=(
            SimpleNamespace(id="fixture", default=True, modalities=("text",)),))
        denied = CodexBackend().run(replace(request, request_id="changed-account"), runtime=runtime)
        assert denied.diagnostics["code"] == "conversation_scope_changed"
        assert code.running


@pytest.mark.parametrize("initial_backend", ["custom", "openhands"])
def test_workspace_backend_switch_preserves_existing_chat_and_model(tmp_path, initial_backend):
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from llm.core.contracts import LLMProfile
    from llm.core.profiles import LLMProfileService
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    runtime = _FakeWorkspaceActionRuntime()
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", initial_backend)
    profiles = LLMProfileService(runtime.settings_manager)
    profiles.save_profile(LLMProfile("local", "Local", "direct", "local/model"))
    profiles.set_role_selection("agent", "local", "local/model")
    role_selection = profiles.get_role_selection("agent")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    window = AgentWorkspaceWindow(runtime=runtime, store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    try:
        first = window.store.session_id
        window.store.append_message(role="user", content="Existing original chat")
        controls = window.views.conversation_controls
        index = controls.backend.findData("codex")
        controls.backend.setCurrentIndex(index)
        controls.backend.activated.emit(index)
        native = window.store.session_id
        assert native != first
        window.conversations.select_model("chosen-model")
        window.store.append_message(role="user", content="Existing native chat")
        window.conversations.open(first)
        assert window.store.session_id == first
        original_binding = ConversationStore(window.store).read()
        assert original_binding["backend_id"] == initial_backend
        if initial_backend == "openhands":
            assert original_binding["profile_id"] == "local"
            assert original_binding["model_id"] == "local/model"
        window.conversations.open(native)
        assert window.store.session_id == native
        assert ConversationStore(window.store).read()["model_id"] == "chosen-model"
        assert profiles.get_role_selection("agent") == role_selection
    finally:
        window.close()


def test_native_assistant_uses_embedding_budget_and_denies_untracked_history(host_factory, tmp_path, monkeypatch):
    import llm.core.chatgpt as account_module
    import ai_agent.backends.codex.backend as backend_module
    from application_test_lab.model_budget import ModelBudget, ModelLimits
    from llm.core.execution_policy import install_execution_policy, remove_execution_policy

    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_: SimpleNamespace(
        email="fixture@example.invalid", models=(SimpleNamespace(id="fixture", default=True, modalities=("text",)),)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend_module, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "fixture")
    request = build_workspace_chat_request(store, text="Explain", invocation_context={}, context_snapshot={})
    budget = ModelBudget()
    budget.begin("native-assistant", ModelLimits(total_tokens=64000))
    install_execution_policy(budget)
    try:
        runtime = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default))
        result = CodexBackend().run(request, runtime=runtime)
        assert result.status == "completed", result.diagnostics
        evidence = budget.snapshot()
        assert evidence["requests"] == 1 and evidence["pending"] == 0
        row = evidence["records"][0]
        assert row["feature"] == "agent" and row["thread_id"] == result.metadata["native_thread_id"]
        assert row["turn_id"] == result.metadata["native_turn_id"]
        assert row["charged_tokens"] > 0  # This fixture does not report usage.
        monkeypatch.setattr(backend_module, "connect", lambda **_: pytest.fail("Untracked history reached native dispatch"))
        denied = CodexBackend().run(replace(request, request_id="followup"), runtime=runtime)
        assert denied.status == "failed" and denied.diagnostics["code"] == "budget_exceeded"
        assert budget.snapshot()["requests"] == 1
    finally:
        budget.end()
        remove_execution_policy(budget)
