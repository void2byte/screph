"""Per-chat OpenHands model selection using the existing LLM selector."""

import pytest
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.conversations.store import ConversationStore
from llm.core.connections import LLMConnectionService
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService


def test_openhands_default_models_are_local_to_chat_and_busy_controls_are_locked(tmp_path, monkeypatch, qt_application):
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    monkeypatch.setattr(
        "llm.core.profiles.read_profile_secret",
        lambda key, default="": "fixture" if key == "LLM_PROFILE_OTHER_API_KEY" else default,
    )
    runtime = _FakeWorkspaceActionRuntime()
    profiles = LLMProfileService(runtime.settings_manager)
    profiles.save_profile(LLMProfile(id="local", label="Local", kind="direct", model="ollama_chat/qwen"))
    profiles.save_profile(LLMProfile(id="other", label="Other", kind="direct", model="openai/other"))
    profiles.set_role_selection("agent", "local", "ollama_chat/qwen")
    window = AgentWorkspaceWindow(runtime=runtime,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    try:
        first = window.store.session_id
        assert ConversationStore(window.store).read()["backend_id"] == "openhands"
        selector = window.views.llm_model_selector
        assert selector.selected_model_id() == "ollama_chat/qwen"
        window.store.append_message(role="user", content="Remember in first chat")
        window.conversations.select_connection_model("local", "ollama_chat/qwen-next")
        assert window.store.session_id == first
        assert profiles.get_role_selection("agent").model_id == "ollama_chat/qwen"
        window.views.set_chat_input_enabled(False, can_stop=True)
        assert not selector.isEnabled() and not window.views.conversation_controls.backend.isEnabled()
        window.views.set_chat_input_enabled(True, can_stop=False)
        selector.combo.setCurrentIndex(selector._find_selection_index("other", "openai/other"))
        second = window.store.session_id
        assert second != first
        assert ConversationStore(window.store).read()["profile_id"] == "other"
        assert profiles.get_role_selection("agent").profile_id == "local"
        window.conversations.open(first)
        assert window.store.session_id == first
        assert selector.selected_model_id() == "ollama_chat/qwen-next"
        window.conversations.open(second)
        assert selector.selected_model_id() == "openai/other"
    finally:
        window.close()


@pytest.mark.parametrize("backend", ["openhands", "codex"])
@pytest.mark.parametrize("consented", [True, False])
def test_text_followup_can_explicitly_authorize_existing_native_images(tmp_path, monkeypatch, qt_application, backend, consented):
    from types import SimpleNamespace
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from ai_agent.chat.request_builder import build_workspace_chat_request
    from ai_agent.chat.llm_handoff import build_llm_handoff_payload
    from ai_agent.conversations.native_history import require_image_history_access, NativeHistoryError
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *_, **__: [])
    runtime = _FakeWorkspaceActionRuntime()
    runtime.settings = SimpleNamespace(**vars(runtime.settings), allow_images=True, context_payload_mode="text_with_images",
                                       attachment_retention_mode="full_project_artifacts", require_artifact_consent=True)
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    binding = ConversationStore(store)
    binding.select(backend, "fixture")
    binding.bind_native("native-fixture", "scope", images=[{"id": "frame"}])
    window = AgentWorkspaceWindow(runtime=runtime, store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    prompts = []
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: prompts.append(state) or consented)
    try:
        state = window._resolve_artifact_consent_for_turn({})
        assert len(prompts) == 1 and state.prompt_shown
        assert state.native_image_history and not state.artifact_ref_count
        assert state.artifact_consent_granted is consented
        assert window._artifact_consent_dialog_text(state)
        request = build_workspace_chat_request(store, text="Continue", invocation_context={}, context_snapshot={},
            settings=runtime.settings, artifact_consent_granted=state.artifact_consent_granted)
        assert not request.attachment_context.image_refs
        policy = build_llm_handoff_payload(request).policy
        if consented:
            require_image_history_access(binding.read(), request, policy, vision=True)
        else:
            with pytest.raises(NativeHistoryError, match="native_image_consent_required"):
                require_image_history_access(binding.read(), request, policy, vision=True)
    finally:
        window.close()
