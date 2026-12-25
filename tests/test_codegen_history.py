"""Code chat history stores display data and selects real native identities."""
from dataclasses import replace
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ide_interaction.codegen.agent_core.conversation_history import CodegenConversationHistory
from ide_interaction.codegen.agent_core.conversation_replay import CodegenConversationIdentity


@pytest.fixture
def history_scope(tmp_path, monkeypatch):
    import ide_interaction.codegen.agent_core.conversation_history as module
    runtime = tmp_path / "runtime"
    sessions = runtime / "codegen" / "sessions"
    native = sessions / "original-session" / "conversations"
    native.mkdir(parents=True)
    monkeypatch.setattr(module, "get_codegen_sessions_root", lambda: sessions)
    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return CodegenConversationIdentity("original-session", str(uuid4()), native, "codex", "profile", workspace, "account")


@pytest.mark.parametrize("backend", ["codex", "openhands"])
def test_history_survives_new_process_session_and_preserves_original_native_storage(history_scope, backend):
    scope = replace(history_scope, backend=backend)
    store = CodegenConversationHistory(scope)
    first = store.ensure_selected()
    store.save_transcript(first.conversation_id, {"messages": [{"role": "user", "content": "First task"}], "events": []})
    second = store.new()
    store.save_transcript(second.conversation_id, {"messages": [{"role": "user", "content": "Second task"}], "events": []})
    store.select(first.conversation_id)
    restarted_native = scope.persistence_dir.parent.parent / "restarted-session" / "conversations"
    restarted_native.mkdir(parents=True)
    restarted = CodegenConversationHistory(replace(scope, session_id="restarted-session",
        conversation_id=str(uuid4()), persistence_dir=restarted_native))
    selected = restarted.ensure_selected()
    assert selected.session_id == "restarted-session"
    assert selected.conversation_id == first.conversation_id
    assert selected.persistence_dir == first.persistence_dir
    assert restarted.transcript(selected.conversation_id)["messages"][0]["content"] == "First task"
    assert {row["id"] for row in restarted.rows()} == {first.conversation_id, second.conversation_id}


@pytest.mark.parametrize("change", ["workspace", "profile", "account", "backend"])
def test_history_scope_never_selects_another_workspace_connection_or_account(history_scope, change):
    original = CodegenConversationHistory(history_scope)
    identity = original.ensure_selected()
    fields = {"workspace": {"workspace_root": history_scope.workspace_root / "other"},
              "profile": {"profile_id": "another-profile"}, "account": {"account_scope": "other-home"},
              "backend": {"backend": "openhands"}}[change]
    other = CodegenConversationHistory(replace(history_scope, **fields))
    assert other.scope_key != original.scope_key
    with pytest.raises(ValueError, match="another workspace"):
        other.identity(identity.conversation_id)
    assert other.ensure_selected().conversation_id != identity.conversation_id


def test_history_rejects_arbitrary_native_paths_and_unknown_ids(history_scope, tmp_path):
    store = CodegenConversationHistory(history_scope)
    identity = store.ensure_selected()
    with pytest.raises(ValueError):
        store.transcript("../../outside")
    data = json.loads(store.path.read_text(encoding="utf-8"))
    data["chats"][0]["persistence_dir"] = str(tmp_path / "unowned" / "conversations")
    store.path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Code session"):
        store.identity(identity.conversation_id)


@pytest.mark.parametrize("broken", [[], {"id": None}, {"id": "bad-id", "persistence_dir": None},
    {"id": 123, "persistence_dir": "missing"}, {"persistence_dir": "missing"}])
def test_incomplete_index_data_is_a_controlled_error(history_scope, broken):
    store = CodegenConversationHistory(history_scope)
    store.ensure_selected()
    data = json.loads(store.path.read_text(encoding="utf-8"))
    if isinstance(broken, list):
        data = broken
    else:
        data["chats"] = [broken]
    store.path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        store.rows()


@pytest.mark.parametrize("backend", ["codex", "openhands"])
def test_selected_history_identity_drives_request_but_current_session_owns_permissions(history_scope, backend, monkeypatch):
    import ide_interaction.codegen.gui.agent_request_builder as builder_module
    import ide_interaction.codegen.agent_core.conversation_replay as replay_module
    from test_codegen_chat_request_builder import _Settings
    scope = replace(history_scope, backend=backend, profile_id="")
    store = CodegenConversationHistory(scope)
    selected = store.ensure_selected()
    selected = store.new()
    current_dir = scope.persistence_dir.parent.parent / "current-session" / "conversations"
    current_dir.mkdir(parents=True)
    monkeypatch.setattr(builder_module, "ensure_current_process_codegen_session", lambda: SimpleNamespace(
        session_id="current-session", conversations_dir=current_dir, action_requests_dir=current_dir.parent / "action_requests"))
    monkeypatch.setattr(builder_module, "resolve_codegen_backend", lambda *_: backend)
    monkeypatch.setattr(replay_module, "current_codegen_conversation_identity", lambda **_: scope)
    request = builder_module.CodegenAgentRequestBuilder().build(builder_module.AgentRequestBuildInput(
        user_message="Continue selected chat", project_json=None, output_dir=scope.workspace_root,
        current_code_file="", current_code="", active_file_path=None, active_snapshot=None,
        selected_code="", settings_manager=_Settings(), tool_policy="read_only", conversation_identity=selected))
    assert request.conversation_id == selected.conversation_id
    assert request.persistence_dir == scope.persistence_dir
    assert request.session_id == "current-session"
    assert request.action_request_store_path == current_dir.parent / "action_requests"
    assert request.permission_mode == "full_access" and request.tool_policy == "read_only"
    assert request.handoff_command_grant is None


def test_history_widget_switch_new_and_busy_use_owned_identity(qtbot, history_scope, monkeypatch):
    from PySide6.QtWidgets import QTextEdit, QWidget
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript
    from ide_interaction.codegen.gui.conversation_history_controller import CodegenConversationHistoryController
    from ui_common.agent_chat.history_panel import ChatHistoryPanel
    from ui_common.agent_chat.transcript_view import ChatTranscriptView
    widget = QWidget()
    qtbot.addWidget(widget)
    widget._chat = ChatTranscript()
    widget.chat_view = ChatTranscriptView(widget)
    widget.chat_input = QTextEdit(widget)
    widget.chat_history_panel = ChatHistoryPanel(widget)
    identities = []
    widget.agent_conversation_replay_controller = SimpleNamespace(set_identity=identities.append)
    widget.agent_chat_controller = SimpleNamespace(refresh_action_requests=lambda: None)
    widget._set_status_message = lambda *_args, **_kwargs: None
    controller = CodegenConversationHistoryController(widget)
    first = controller.set_scope(history_scope)
    widget._chat.add(role="user", content="First prompt")
    widget._chat.append_to_view(widget.chat_view, label="User", text="First prompt")
    controller.save()
    controller.new()
    second = controller.identity
    assert first.conversation_id != second.conversation_id
    assert widget._chat.messages == []
    controller.set_busy(True)
    controller.select(first.conversation_id)
    controller.new()
    assert controller.identity == second
    assert not widget.chat_history_panel.new_button.isEnabled()
    assert len(controller.store.rows()) == 2
    controller.set_busy(False)
    controller.select(first.conversation_id)
    assert controller.identity.conversation_id == first.conversation_id
    assert identities[-1].conversation_id == first.conversation_id
    assert widget._chat.messages[0]["content"] == "First prompt"
    # A damaged candidate never replaces the active identity or visible history.
    damaged = controller.store.root / (second.conversation_id + ".json")
    damaged.write_text(json.dumps({"schema": "screph.codegen.chat_transcript.v1", "id": second.conversation_id,
        "scope": controller.store.scope_key, "transcript": {"messages": [], "events": "invalid"}}), encoding="utf-8")
    controller.select(second.conversation_id)
    assert controller.identity.conversation_id == first.conversation_id
    assert widget._chat.messages[0]["content"] == "First prompt"
    assert controller.store.ensure_selected().conversation_id == first.conversation_id
    damaged.write_text(json.dumps({"schema": "screph.codegen.chat_transcript.v1", "id": second.conversation_id,
        "scope": controller.store.scope_key, "transcript": {"messages": [], "events": []}}), encoding="utf-8")
    def failed_save(*_args, **_kwargs):
        raise OSError("storage unavailable")
    monkeypatch.setattr(controller.store, "save_transcript", failed_save)
    controller.select(second.conversation_id)
    controller.new()
    assert controller.identity.conversation_id == first.conversation_id
    assert widget._chat.messages[0]["content"] == "First prompt"


def test_empty_history_title_uses_panel_translation_and_preserves_authored_title(qtbot):
    from PySide6.QtCore import QCoreApplication, QTranslator
    from PySide6.QtWidgets import QWidget
    from ide_interaction.codegen.gui.conversation_history_controller import CodegenConversationHistoryController
    from ui_common.agent_chat.history_panel import ChatHistoryPanel
    class EnglishHistory(QTranslator):
        def isEmpty(self):
            return False
        def translate(self, context, source, disambiguation=None, n=-1):
            if context == "ChatHistoryPanel" and source == "Новый диалог":
                return "New conversation"
            return ""
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.chat_history_panel = ChatHistoryPanel(widget)
    controller = CodegenConversationHistoryController(widget)
    controller.identity = SimpleNamespace(backend="codex", conversation_id="empty")
    rows = [{"id": "empty", "title": ""}, {"id": "named", "title": "Моя задача"}]
    controller.store = SimpleNamespace(rows=lambda: rows)
    controller.render()
    assert widget.chat_history_panel._rows[0]["title"] == ""
    translator = EnglishHistory()
    try:
        QCoreApplication.installTranslator(translator)
        QCoreApplication.processEvents()
        assert widget.chat_history_panel.entries.item(0).text() == "New conversation\nCodex"
        assert widget.chat_history_panel.entries.item(1).text() == "Моя задача\nCodex"
        assert rows[0]["title"] == ""
        assert controller.identity.conversation_id == "empty"
    finally:
        QCoreApplication.removeTranslator(translator)
        QCoreApplication.processEvents()


def test_stored_chats_switch_actual_codex_threads_and_resume_selected(history_scope, monkeypatch, backend_runtime):
    from test_codegen_codex_backend import _request
    from runtime.agent_skills import SkillLibrary
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *_args, **_kwargs: ([], [], [], "fixture"))
    monkeypatch.setattr(SkillLibrary, "_scope_identity", lambda *_args, **_kwargs: ("fixture", False, "fixture"))
    backend, host, _ = backend_runtime
    monkeypatch.setattr(backend, "_compose_workspace_message", lambda _: "fast")
    store = CodegenConversationHistory(history_scope)
    first = store.ensure_selected()
    second = store.new()
    results = []
    for identity in (first, second, first):
        request = replace(_request(history_scope.workspace_root), conversation_id=identity.conversation_id,
            persistence_dir=identity.persistence_dir)
        result = backend.execute_chat(request=request)
        assert result["success"], result["details"]
        results.append(result)
    assert results[0]["recovery"]["native_thread_id"] == results[2]["recovery"]["native_thread_id"]
    assert results[0]["recovery"]["native_thread_id"] != results[1]["recovery"]["native_thread_id"]
    methods = [row["method"] for row in host.rpc.request("fixture/inspect")["requests"]]
    assert methods.count("thread/start") == 2 and methods.count("thread/resume") == 1


from test_codegen_codex_backend import backend_runtime, host_factory
