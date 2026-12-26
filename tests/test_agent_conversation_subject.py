"""The window names what a conversation is about, and exactly that reaches the model."""

from dataclasses import replace
import json

import pytest
from PySide6.QtWidgets import QWidget

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.context_builder import build_context_snapshot
from ai_agent.ui import selector_integration as selector_ui
from ai_agent.ui.workspace import AgentWorkspaceWindow, open_agent_workspace
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from screen_selector.selector.domain.features import FeatureMatch
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ImageAnnotationEntry
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_ai_agent_element_commands import _choice, commands
from tests.test_ai_agent_request_execution import provider


@pytest.fixture
def chat(commands, qtbot, tmp_path, monkeypatch):
    """The Selector's own agent window, opened by its real entry points."""
    canvas = commands.canvas
    canvas.graph_manager.elements["2"].name = "Вход"
    canvas.feature_matches_cache["match-1"] = FeatureMatch(
        feature_id="feat_1", id="match-1", bbox={"x": 1, "y": 1, "w": 5, "h": 5})
    canvas.graph_manager.elements["3"].image_series.append(
        ImageAnnotationEntry(image_path="frame.png", annotation="", annotation_target_id="series-1"))
    canvas.graph_manager.add_edge_object(
        Edge(EdgeEndpoint.element("2"), EdgeEndpoint.element("3"), id="edge-1"))
    host = QWidget()
    qtbot.addWidget(host)
    host.canvas_controller = canvas
    host.project_undo_service = commands.history
    monkeypatch.setattr(selector_ui, "ensure_selector_agent_runtime", lambda _: commands.runtime)
    sent = []

    def answer(request, *, context_override=None, **_):
        sent.append((request.context_snapshot["payload"], context_override))
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Готово")

    commands.answer, commands.sent, commands.host = answer, sent, host
    monkeypatch.setattr(commands.runtime, "run_chat_request", answer)
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(
        runtime=commands.runtime, context=selector_ui.build_selector_context(host), parent=host, store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"))
    qtbot.addWidget(window)
    host.ai_agent_workspace = window
    window.show()
    commands.window = window
    return commands


def open_about(host, runtime, kind, identity):
    """The window opens about a named object, as from a hint of the agent."""
    open_agent_workspace(host, runtime=runtime, initial_task="Помоги", context=build_context_snapshot(
        source="selector", competence="canvas", subject_type=kind, subject_id=identity,
        metadata={"entrypoint": "proactive_popup"}))


def _send(chat, qtbot, channel="text"):
    before = len(chat.sent)
    if channel == "voice":
        recorded = selector_ui.prepare_selector_voice_task(chat.host)
        selector_ui.stage_selector_voice_task(chat.host, "Что это?", voice_context=recorded)
        chat.window.submit_task()
    else:
        chat.window.submit_task_text("Что это?")
    qtbot.waitUntil(lambda: len(chat.sent) > before and not chat.window.is_chat_busy(), timeout=20000)
    payload, context = chat.sent[-1]
    assert (payload["subject_type"], payload["subject_id"]) == (context.subject_type, context.subject_id)
    return payload


def _select(chat, element_id):
    chat.canvas.set_selection_subject(SelectionSubject.element(element_id))


def _line(chat):
    return chat.window.subject_line.text()


@pytest.mark.parametrize("channel", ["text", "voice"])
@pytest.mark.parametrize("kind, subject_id, shown", [
    ("match", "match-1", "совпадение признака"),
    ("image_series_entry", "series-1", "изображение из серии рамки «Frame 3»"),
    ("edge", "edge-1", "связь «Вход» → «Frame 3»"),
    ("element", "2", "рамка «Вход»"),
], ids=["match", "series", "edge", "element"])
def test_conversation_about_an_object_keeps_it_while_the_selection_moves(chat, qtbot, kind, subject_id, shown, channel):
    open_about(chat.host, chat.runtime, kind, subject_id)
    _select(chat, "4")
    chat.canvas.current_project_file_path = "C:/projects/saved.json"

    payload = _send(chat, qtbot, channel)

    assert (payload["subject_type"], payload["subject_id"]) == (kind, subject_id)
    assert payload["project_path"] == "C:/projects/saved.json"
    assert "4" not in payload["metadata"].get("selected_element_ids", ())
    assert shown in _line(chat)


def test_general_conversation_follows_the_selection_and_says_so(chat, qtbot):
    qtbot.waitUntil(lambda: _line(chat) == "О чём: весь проект")
    _select(chat, "2")
    qtbot.waitUntil(lambda: _line(chat) == "О чём: рамка «Вход» — текущее выделение")
    assert _send(chat, qtbot)["subject_id"] == "2"
    _select(chat, "4")
    assert _send(chat, qtbot)["metadata"]["selected_element_ids"] == ["4"]
    assert chat.window.subject_line.take_button.isHidden()


def test_continuation_after_confirmation_stays_with_the_subject_of_its_task(chat, provider, qtbot, monkeypatch):
    """The general conversation follows the selection, but not in the middle of a task."""
    monkeypatch.delattr(chat.runtime, "run_chat_request")
    subjects = []

    def invoke(call):
        context = chat.window.context
        subjects.append((context.subject_type, context.subject_id, tuple(context.metadata["selected_element_ids"])))
        replies = (_choice("canvas.query_elements", {"selected_only": True}),
                   _choice("canvas.delete_elements", {"query_ref": _last_query(call)}),
                   json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"}))
        return LLMInvokeResponse(replies[len(subjects) - 1], call.profile_id, call.model_id,
                                 usage=LLMUsage(1, 1, 2))

    provider[0].invoke = invoke
    window = chat.window
    _select(chat, "2")
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text("Удали эту рамку")
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation" and not window.is_chat_busy(),
                    timeout=20000)
    _select(chat, "4")
    qtbot.waitUntil(lambda: _line(chat) == "О чём: рамка «Вход»")
    window._approve_action_record(next(row for row in window.store.load_actions(limit=30)
                                       if row["metadata"].get("phase") == "proposed_action"))
    qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=20000)
    assert subjects == [("element", "2", ("2",))] * 3


def _last_query(call):
    turns = json.loads(call.user_prompt).get("tool_conversation") or ()
    return turns[-1]["result"]["output"].get("query_ref", "") if turns else ""


def test_deleted_subject_is_named_missing_and_the_question_still_goes(chat, qtbot):
    open_about(chat.host, chat.runtime, "match", "match-1")
    shown = _line(chat)
    chat.canvas.feature_matches_cache.clear()
    chat.canvas.features_changed_signal.emit()

    payload = _send(chat, qtbot)

    assert payload["subject_id"] == "match-1" and payload["metadata"]["subject_missing"] is True
    qtbot.waitUntil(lambda: _line(chat) == shown + " — такого предмета в открытом проекте уже нет")
    qtbot.waitUntil(lambda: not chat.window.subject_line.take_button.isHidden())


def test_tools_say_why_the_selection_is_not_part_of_the_question(commands):
    commands.canvas.set_selection_subject(SelectionSubject.element("4"))
    about_match = replace(commands.context, subject_type="match", subject_id="match-1")
    session = commands.runtime.create_tool_session(
        commands.request, commands.runtime.refresh_chat_context(about_match))
    result = session.invoke("canvas.query_elements", {"selected_only": True}).payload
    assert result["error_code"] == "agent.no_selected_elements"
    assert "Взять текущее выделение" in result["message"]


def test_person_leaves_a_hint_without_selecting_anything(chat, qtbot):
    window = chat.window
    chat.settings.set_setting("ai_agent.activation_mode", "proactive")
    event = chat.runtime.publish_event(kind="agent.updates.check_finished", source="updates", payload={})
    window._open_hint_in_chat(next(hint for hint in chat.runtime.pending_hints() if hint.event_id == event.event_id))
    assert _line(chat) == "О чём: подсказка агента"
    button = window.subject_line.take_button
    assert button.text() == "Спросить обо всём проекте" and not button.isHidden()
    button.click()
    assert _line(chat) == "О чём: весь проект"
    assert _send(chat, qtbot)["competence"] == "canvas"


def test_same_id_in_another_project_is_not_the_subject(chat, qtbot):
    """Numbers of frames repeat between projects."""
    open_about(chat.host, chat.runtime, "element", "2")
    chat.canvas._project_generation += 1
    chat.canvas.current_project_file_path = "C:/projects/other.json"
    selector_ui.open_selector_agent_workspace(chat.host)
    # The history on screen belongs to the open project even though the subject stays.
    assert chat.window._session_metadata()["project_path"] == "C:/projects/other.json"
    payload = _send(chat, qtbot)
    assert payload["metadata"]["subject_missing"] is True
    assert "уже нет" in _line(chat)


def test_person_moves_a_conversation_to_the_selection_with_one_button(chat, qtbot):
    open_about(chat.host, chat.runtime, "match", "match-1")
    button = chat.window.subject_line.take_button
    assert button.isHidden()  # Nothing else is selected.
    _select(chat, "4")
    qtbot.waitUntil(lambda: not button.isHidden())
    button.click()
    assert button.isHidden()
    assert _send(chat, qtbot)["subject_id"] == "4"
    _select(chat, "2")
    assert _send(chat, qtbot)["subject_id"] == "2"


def test_each_conversation_in_history_keeps_its_own_subject(chat, qtbot):
    window = chat.window
    open_about(chat.host, chat.runtime, "match", "match-1")
    _send(chat, qtbot)
    about_match = window.store.session_id
    _select(chat, "4")

    window.conversations.new()
    assert _send(chat, qtbot)["subject_id"] == "4"
    window.conversations.open(about_match)

    assert window.store.session_id == about_match
    assert "совпадение признака" in _line(chat)
    assert _send(chat, qtbot)["subject_id"] == "match-1"
