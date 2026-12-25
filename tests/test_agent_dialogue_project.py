"""An open dialogue and its unfinished task stay with the project a person saves."""

import json
from threading import Event

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.service import ConversationProject, conversation_service
from ai_agent.conversations.store import ConversationStore
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from tests.test_agent_conversation_subject import _last_query, _select, chat
from tests.test_ai_agent_element_commands import _choice, commands
from tests.test_ai_agent_request_execution import provider


def _save(chat, previous, path, *, whole=True):
    chat.canvas.current_project_file_path = path
    conversation_coordinator().project_saved(previous, path, whole=whole)


def _project(chat):
    return chat.window.store.load_session_metadata()["project_path"]


def test_task_goes_on_after_the_first_save_of_its_project(chat, provider, qtbot, monkeypatch, tmp_path):
    monkeypatch.delattr(chat.runtime, "run_chat_request")
    calls = []

    def invoke(call):
        calls.append(call)
        replies = (_choice("canvas.query_elements", {"selected_only": True}),
                   _choice("canvas.delete_elements", {"query_ref": _last_query(call)}),
                   json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"}))
        return LLMInvokeResponse(replies[len(calls) - 1], call.profile_id, call.model_id, usage=LLMUsage(1, 1, 2))

    provider[0].invoke = invoke
    window, path = chat.window, str(tmp_path / "menu.json")
    assert window.store.load_session_metadata()["document"] == conversation_service().project.document
    _select(chat, "2")
    window.submit_task_text("Удали эту рамку")
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation" and not window.is_chat_busy(),
                    timeout=20000)

    _save(chat, conversation_service().project, path)

    assert _project(chat) == window.context.project_path == path
    assert "document" not in window.store.load_session_metadata()
    window._approve_action_record(next(row for row in window.store.load_actions(limit=30)
                                       if row["metadata"].get("phase") == "proposed_action"))
    qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=20000)
    assert window.store.session_id in {row["session_id"] for row in window.conversations.rows()}


def test_dialogue_moves_when_the_turn_that_holds_its_files_ends(chat, qtbot, monkeypatch, tmp_path):
    begun, end = Event(), Event()

    def answer(request, **_):
        with ConversationStore(chat.window.store).lock():
            begun.set()
            end.wait(20)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Готово")

    monkeypatch.setattr(chat.runtime, "run_chat_request", answer)
    first, second = str(tmp_path / "menu.json"), str(tmp_path / "copy.json")
    chat.window.submit_task_text("Что это?")
    qtbot.waitUntil(begun.is_set, timeout=20000)

    _save(chat, conversation_service().project, first)
    _save(chat, ConversationProject(first), second, whole=False)
    assert _project(chat) == ""
    end.set()
    qtbot.waitUntil(lambda: not chat.window.is_chat_busy(), timeout=20000)

    assert _project(chat) == chat.window.context.project_path == second


def test_finished_dialogue_stays_with_the_former_project_when_a_copy_is_saved(chat, tmp_path):
    first, second = str(tmp_path / "menu.json"), str(tmp_path / "copy.json")
    _save(chat, conversation_service().project, first)
    _save(chat, ConversationProject(first), second, whole=False)
    assert _project(chat) == first
