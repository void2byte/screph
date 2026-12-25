"""Native usage reaches the UI with a per-turn baseline that survives resume."""

from types import SimpleNamespace
import pytest

from ai_agent.backends.codex.backend import CodexBackend
from llm.core.native_execution import NativeAgentExecution
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.store import ConversationStore
from runtime.agent_hosts.codex.client import CodexClient
from test_codex_shared_host import host_factory


def test_native_usage_callback_without_lab_policy_and_with_scope():
    updates = []
    execution = NativeAgentExecution(None, updates.append)
    execution.thread_id, execution.turn_id = "thread", "turn"
    payload = {"threadId": "foreign", "turnId": "turn", "tokenUsage": {"total": {
        "totalTokens": 150, "inputTokens": 120, "outputTokens": 30, "cachedInputTokens": 40,
    }}}
    execution.observe("thread/tokenUsage/updated", payload)
    assert updates == []
    payload["threadId"] = "thread"
    execution.observe("thread/tokenUsage/updated", payload)
    assert updates[-1]["scope"] == "turn"
    assert updates[-1]["prompt_tokens"] == 120
    assert updates[-1]["cache_read_tokens"] == 40
    assert updates[-1]["total_tokens"] == 150
    assert updates[-1]["cost_usd"] is None


@pytest.mark.parametrize("prior", [0, 1000])
def test_resumed_usage_counts_current_turn_when_native_counter_resets_or_continues(prior):
    from ai_agent.chat.usage import AgentUsageAccumulator
    from ai_agent.ui.workspace_records import _compact_chat_result_payload

    updates = []
    execution = NativeAgentExecution(None, updates.append)
    execution.usage.has_history = True
    execution.thread_id = "thread"
    execution.dispatch()
    def event(total, last):
        return {"threadId": "thread", "turnId": "turn", "tokenUsage": {
            "total": {"inputTokens": prior+total, "outputTokens": 10, "totalTokens": prior+total+10},
            "last": {"inputTokens": last, "outputTokens": 10, "totalTokens": last+10},
        }}
    execution.observe("thread/tokenUsage/updated", event(100, 100))
    assert updates == []  # An early event belongs only to the returned turn ID.
    execution.bind_turn("turn")
    execution.observe("thread/tokenUsage/updated", event(150, 50))
    execution.observe("thread/tokenUsage/updated", event(150, 50))
    assert updates[-1]["total_tokens"] == 160
    saved = _compact_chat_result_payload({"usage": updates[-1]})["usage"]
    usage = AgentUsageAccumulator()
    usage.restore({"source": "codex", "scope": "turn", "total_tokens": 80}, request_id="previous")
    usage.restore(saved, request_id="current")
    usage.restore(saved, request_id="current")
    assert usage.snapshot()["total_tokens"] == 240


def test_resumed_usage_without_last_call_does_not_invent_turn_cost():
    from runtime.agent_hosts.codex.usage import NativeTurnUsage

    usage = NativeTurnUsage()
    usage.has_history = True
    observed = usage.observe({"total": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}})
    assert observed["total_tokens"] is None and not observed["usage_complete"]


@pytest.mark.parametrize("task,status", [("usage answer", "completed"), ("usage fail", "failed")])
def test_native_usage_is_delivered_live_and_persisted(host_factory, tmp_path, monkeypatch, task, status):
    import ai_agent.backends.codex.backend as backend_module
    import llm.core.chatgpt as account_module

    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_: SimpleNamespace(
        email="fixture@example.invalid", models=(SimpleNamespace(id="fixture", default=True, modalities=("text",)),)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend_module, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "fixture")
    request = build_workspace_chat_request(store, text=task, invocation_context={}, context_snapshot={})
    updates = []
    result = CodexBackend().run(request, runtime=SimpleNamespace(settings_manager=SimpleNamespace(
        get_setting=lambda _key, default=None, **_: default)), usage_callback=updates.append)
    assert result.status == status
    assert len(updates) == 1
    assert result.usage == updates[0]
    assert result.usage["total_tokens"] == 120
    assert result.usage["cost_usd"] is None


def test_new_codex_chat_inherits_role_model_and_keeps_existing_chat_choice(tmp_path):
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from llm.core.contracts import LLMProfile
    from llm.core.profiles import LLMProfileService
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    runtime = _FakeWorkspaceActionRuntime()
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "codex")
    profiles = LLMProfileService(runtime.settings_manager)
    profiles.save_profile(LLMProfile("account", "Account", "chatgpt", "account-default"))
    profiles.set_role_selection("agent", "account", "gpt-5.5")
    window = AgentWorkspaceWindow(runtime=runtime,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    try:
        assert ConversationStore(window.store).read()["model_id"] == "gpt-5.5"
        assert window.views.conversation_controls.model.currentData() == "gpt-5.5"
        window.conversations.select_model("explicit-other-model")
        window.store.append_message(role="user", content="Saved task")
        existing = window.store.session_id
        window.conversations.new("codex")
        assert ConversationStore(window.store).read()["model_id"] == "gpt-5.5"
        window.conversations.open(existing)
        assert ConversationStore(window.store).read()["model_id"] == "explicit-other-model"
    finally:
        window.close()
