"""Tasks prepared by the program join the unsent message instead of replacing it."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from ai_agent import AIAgentRuntime
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.ui.workspace import AgentWorkspaceWindow, open_agent_workspace
from tests.test_agent_chat_recovery import chat, isolated_model_catalog
from tests.test_ai_agent_workspace_hints import _FakeSettingsManager

DRAFT = "Проверь отступы\nи цвета"


def _undo(qtbot, editor):
    qtbot.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)


def _opener(owner, chat, qtbot, tmp_path):
    """The window of one agent entry point and its ordinary opening function."""
    parent = QWidget()
    qtbot.addWidget(parent)
    stores = {"store": AgentWorkspaceStore(sessions_root=tmp_path / owner),
              "state_store": AgentWorkspaceStateStore(path=tmp_path / (owner + ".json"))}
    if owner == "general":
        window = parent.ai_agent_workspace = chat.window
        return window, lambda task, submit=False: open_agent_workspace(
            parent, runtime=chat.runtime, context=window.context, initial_task=task, submit_initial_task=submit)
    if owner == "cv":
        from ai_agent.ui.cv_workspace import CVAgentWorkspaceWindow, open_cv_agent_workspace_window
        context = replace(chat.window.context, source="cv_panel", competence="cv")
        window = CVAgentWorkspaceWindow(runtime=chat.runtime, context=context, parent=parent, **stores)
        parent.ai_agent_cv_diagnostics_workspace = window
        return window, lambda task, submit=False: open_cv_agent_workspace_window(
            parent, runtime=chat.runtime, context=context, initial_task=task, submit_initial_task=submit)
    from ai_agent.ui.model_training_workspace import ModelTrainingAgentWorkspaceWindow, open_model_training_agent_workspace_window
    from tests.test_ai_agent_model_training import _port
    port = _port()
    window = ModelTrainingAgentWorkspaceWindow(runtime=chat.runtime, port=port, parent=parent, **stores)
    parent.model_training_agent_workspace = window
    return window, lambda task, submit=False: open_model_training_agent_workspace_window(
        parent, runtime=chat.runtime, port=port, initial_task=task, submit_initial_task=submit)


@pytest.mark.parametrize("owner", ["general", "cv", "learning"])
def test_asking_the_agent_extends_the_draft_once_and_ctrl_z_removes_it(chat, qtbot, tmp_path, owner):
    window, ask = _opener(owner, chat, qtbot, tmp_path)
    editor = window.views.task_edit
    editor.insertPlainText(DRAFT)

    ask("Помоги с рамкой 7")
    assert editor.toPlainText() == DRAFT + "\n\nПомоги с рамкой 7"
    ask("Помоги с рамкой 7")
    assert editor.toPlainText() == DRAFT + "\n\nПомоги с рамкой 7"
    ask("Помоги с рамкой 71")
    ask("Помоги с рамкой 7")
    assert editor.toPlainText() == DRAFT + "\n\nПомоги с рамкой 7\n\nПомоги с рамкой 71"

    _undo(qtbot, editor)
    _undo(qtbot, editor)
    assert editor.toPlainText() == DRAFT


@pytest.mark.parametrize("source", ["hint", "action"])
def test_hint_and_action_edit_extend_the_draft(qtbot, tmp_path, source):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    window = AgentWorkspaceWindow(
        runtime=runtime, context=AgentContextSnapshot(source="workspace"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions"),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"))
    qtbot.addWidget(window)
    editor = window.views.task_edit
    editor.insertPlainText(DRAFT)

    if source == "hint":
        runtime.publish_event(kind="agent.docs.search_requested", source="docs",
                              payload={"query": "voice settings"}, event_id="draft_hint")
        window._open_hint_in_chat(runtime.pending_hints()[0])
        added = "agent.docs.search_requested"
    else:
        window._edit_action_record({"id": "a1", "action_kind": "voice.command", "summary": "Скрой рамку"})
        added = "Скрой рамку"

    assert editor.toPlainText().startswith(DRAFT + "\n\n") and added in editor.toPlainText()
    _undo(qtbot, editor)
    assert editor.toPlainText() == DRAFT


def test_words_dictated_in_a_dialogue_wait_in_its_draft(chat):
    window, left = chat.window, []
    window.views.dictation = SimpleNamespace(leave=left.append, recording=False)
    window.views.task_edit.insertPlainText(DRAFT)
    first = window.store.session_id

    window.conversations.new()
    left.pop(0)("на втором кадре")  # the recognizer answers when another dialogue is open

    assert not window.views.task_edit.toPlainText()
    window.conversations.open(first)
    assert window.views.task_edit.toPlainText() == DRAFT + "\n\nна втором кадре"


@pytest.mark.parametrize("typed", ["", " и сохрани"])
def test_sending_clears_only_the_text_that_was_sent(chat, monkeypatch, typed):
    sent = []
    monkeypatch.setattr(chat.window._chat_execution, "start", lambda request, context: sent.append(request.text))
    editor = chat.window.views.task_edit
    editor.setPlainText("Проверь рамку\n")

    def prepare(request):  # A consent question or a slow snapshot leaves the field open for typing.
        editor.insertPlainText(typed)
        return request

    chat.runtime.prepare_chat_request = prepare
    chat.window.submit_task()

    assert sent == ["Проверь рамку"]
    assert editor.toPlainText() == (typed + "Проверь рамку\n" if typed else "")


@pytest.mark.parametrize("owner", ["general", "cv", "learning"])
def test_a_task_sent_by_the_program_leaves_the_draft_alone(chat, monkeypatch, qtbot, tmp_path, owner):
    window, ask = _opener(owner, chat, qtbot, tmp_path)
    sent, pictures = [], []
    monkeypatch.setattr(window._chat_execution, "start", lambda request, context: (
        sent.append(request.text), pictures.extend(request.transient_images)))
    editor, attached = window.views.task_edit, window.views.frame_attachment
    editor.insertPlainText(DRAFT)
    attached.capture()
    frames = attached.frames
    assert frames

    ask("Объясни состояние", submit=True)
    assert sent == ["Объясни состояние"] and not pictures
    assert editor.toPlainText() == DRAFT and attached.frames == frames

    # A refused task waits in the draft instead of disappearing.
    with monkeypatch.context() as busy:
        busy.setattr(type(window._chat_execution), "busy", property(lambda _self: True))
        ask("Объясни результат", submit=True)
    assert sent == ["Объясни состояние"]
    assert editor.toPlainText() == DRAFT + "\n\nОбъясни результат" and attached.frames == frames
