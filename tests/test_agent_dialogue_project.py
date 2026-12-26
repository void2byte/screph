"""An open dialogue and its unfinished task stay with the project a person saves."""

import json
from pathlib import Path
from threading import Event

import pytest

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.contracts import ActionStatus
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.service import ConversationProject, conversation_service
from ai_agent.conversations.store import ConversationStore
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from tests.test_agent_conversation_subject import _last_query, _select, chat
from tests.test_ai_agent_element_commands import _choice, commands
from tests.test_ai_agent_request_execution import provider


def _save(chat, previous, path, *, whole=True):
    # The next turn resolves project skills from the file already published by Save.
    Path(path).write_text("{}", encoding="utf-8")
    chat.canvas.current_project_file_path = path
    conversation_coordinator().project_saved(previous, path, whole=whole)


def _project(chat):
    return chat.window.store.load_session_metadata()["project_path"]


@pytest.fixture
def deletion(chat, provider, qtbot, monkeypatch):
    monkeypatch.delattr(chat.runtime, "run_chat_request")
    calls = []

    def invoke(call):
        calls.append(call)
        replies = (_choice("canvas.query_elements", {"selected_only": True}),
                   _choice("canvas.delete_elements", {"query_ref": _last_query(call)}),
                   json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"}))
        return LLMInvokeResponse(replies[len(calls) - 1], call.profile_id, call.model_id, usage=LLMUsage(1, 1, 2))

    provider[0].invoke = invoke
    window = chat.window
    assert window.store.load_session_metadata()["document"] == conversation_service().project.document
    _select(chat, "2")
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text("Удали эту рамку")
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation" and not window.is_chat_busy(),
                    timeout=20000)
    return next(row for row in window.store.load_actions(limit=30)
                if row["metadata"].get("phase") == "proposed_action")


def test_task_goes_on_after_the_first_save_of_its_project(chat, deletion, qtbot, tmp_path):
    window, path = chat.window, str(tmp_path / "menu.json")
    before = set(chat.canvas.elements_cache)
    _save(chat, conversation_service().project, path)

    assert _project(chat) == window.context.project_path == path
    assert "document" not in window.store.load_session_metadata()
    result = window._approve_action_record(deletion)
    assert result.status == ActionStatus.APPLIED, result
    qtbot.waitUntil(lambda: not window._task_state.live and not window.is_chat_busy(), timeout=20000)
    assert window._task_state.phase == "completed", window.views.status_label.text()
    assert set(chat.canvas.elements_cache) == before - {"2"}
    assert chat.history.stack.count() == 1
    assert window.store.session_id in {row["session_id"] for row in window.conversations.rows()}


@pytest.mark.parametrize("change", ["other_document", "changed_frame", "source", "removed_frame", "save_as"])
def test_first_save_cannot_redirect_a_preview(chat, deletion, tmp_path, change):
    previous, path = conversation_service().project, str(tmp_path / "menu.json")
    if change == "other_document":
        previous = ConversationProject(document="another")
    if change == "changed_frame":
        chat.canvas.elements_cache["2"].name = "Edited while waiting"
    if change == "source":
        chat.canvas._source_revision += 1
    _save(chat, previous, path)
    if change == "removed_frame":
        chat.canvas.elements_cache.pop("2")
    if change == "save_as":
        _save(chat, ConversationProject(path), str(tmp_path / "copy.json"), whole=False)
    before = set(chat.canvas.elements_cache)
    result = chat.window._approve_action_record(deletion)
    assert result.error_code == "agent.preview_context_stale", result
    assert set(chat.canvas.elements_cache) == before
    assert chat.history.stack.count() == 0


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
