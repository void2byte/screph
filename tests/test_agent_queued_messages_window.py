"""Messages the person writes while the Screph agent works, in its windows (ADR-051, section 4)."""

from __future__ import annotations

import json
from queue import Empty, Queue

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.service import ConversationProject, conversation_service
from ai_agent.ui import workspace
from ai_agent.ui.workspace import AgentWorkspaceWindow
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from ui_common.application_shutdown import ApplicationShutdownBarrier
from tests.agents_stop_test_support import stop, written  # noqa: F401
from tests.test_ai_agent_element_commands import _choice, commands  # noqa: F401
from tests.test_ai_agent_request_execution import provider  # noqa: F401
from tests.test_ai_agent_roi_chat import Target, host  # noqa: F401
from tests.test_ai_agent_task_lifecycle import window_for
from tests.test_ai_agent_workspace_chat_runtime import _build_context_snapshot_for_test, _FakeWorkspaceActionRuntime


@pytest.fixture(autouse=True)
def closes_with_work(monkeypatch):
    """The person closes a window although its agent works."""
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation", lambda *_args: True)


class Runtime(_FakeWorkspaceActionRuntime):
    """An executor that does what the test says: a step, an answer, a failure."""

    def __init__(self):
        super().__init__()
        self.settings_manager.set_setting("ai_agent.enabled", True)
        self.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
        self.requests, self.taken, self.orders = [], [], Queue()

    def run_chat_request(self, request, *, should_stop=None, **_kwargs):
        self.requests.append(request)
        request.messages.accepted()
        while not should_stop():
            try:
                order = self.orders.get(timeout=.01)
            except Empty:
                continue
            if order == "step":
                self.taken.append(request.messages.take())
                request.messages.accepted()
            else:
                return AgentChatResult(request.request_id, request.session_id, order, "Ответ")
        return AgentChatResult(request.request_id, request.session_id, "cancelled", "Остановлено")


class Chat:
    def __init__(self, qtbot, tmp_path, runtime=None):
        self.qtbot, self.tmp_path = qtbot, tmp_path
        self.runtime = runtime or Runtime()
        self.window = AgentWorkspaceWindow(
            runtime=self.runtime, context=_build_context_snapshot_for_test(),
            store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="chat",
                                      mirror_project_history=False),
            state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"))
        qtbot.addWidget(self.window, before_close_func=lambda window: self.drain())
        self.views, self.held = self.window.views, self.window.queued_messages.held_row

    def drain(self):
        self.window.stop_task()
        # pytest-qt has already scheduled the parent of a frame chat for deletion. The wait can delete the chat
        # before its cancelled worker reports, and a deleted chat stays busy for good.
        self.wait(lambda: not isValid(self.window) or not self.window.is_chat_busy())

    def wait(self, condition):
        self.qtbot.waitUntil(lambda: bool(condition()), timeout=30_000)

    def write(self, text):
        """As the person does: the field and Enter."""
        self.views.task_edit.setPlainText(text)
        self.qtbot.keyClick(self.views.task_edit, Qt.Key.Key_Return)

    def works(self, requests=1):
        self.wait(lambda: len(self.runtime.requests) == requests)

    def order(self, *orders):
        for order in orders:
            self.runtime.orders.put(order)

    def ends(self):
        self.wait(lambda: not self.window.has_live_task())

    def shown(self, text):
        """The message with this text as the dialogue shows it."""
        return next((row for row in self.views.transcript_view._messages
                     if row.role == "user" and row.content == text), None)

    def commands(self, text):
        return [command for _label, command in self.shown(text).actions]

    def click(self, text, command):
        self.views.transcript_view.command_activated.emit(self.shown(text).id, command)

    def go_on(self):
        self.qtbot.mouseClick(self.window.queued_messages.resume_button, Qt.MouseButton.LeftButton)

    def quiet(self):
        """Everything that was going to happen by itself has happened."""
        self.qtbot.wait(150)

    @property
    def texts(self):
        return [request.text for request in self.runtime.requests]


@pytest.fixture
def chat(qtbot, tmp_path):
    return Chat(qtbot, tmp_path)


def test_enter_sends_while_the_agent_works_and_the_message_starts_the_next_request(chat):
    chat.write("Первое")
    chat.works()
    assert not chat.views.stop_btn.isHidden() and not chat.views.send_btn.busy
    assert chat.views.task_edit.isEnabled() and chat.views.clear_input_action.isEnabled()
    assert not chat.views.conversation_controls.backend.isEnabled()

    chat.write("Второе")

    assert not chat.views.task_edit.toPlainText()
    assert chat.window.is_chat_busy() and len(chat.runtime.requests) == 1
    chat.wait(lambda: chat.shown("Второе").label.endswith(" · ждёт"))
    assert chat.commands("Второе") == ["edit", "withdraw"]
    assert "№" not in chat.shown("Первое").label  # it began at once, there is nothing to explain
    chat.order("completed", "completed")
    chat.works(requests=2)
    chat.ends()
    chat.wait(lambda: "готово" in chat.shown("Второе").label)
    assert chat.texts == ["Первое", "Второе"] and chat.commands("Второе") == []
    assert chat.held.isHidden() and chat.views.stop_btn.isHidden()


def test_a_message_joins_the_work_at_its_next_step(chat):
    chat.write("Первое")
    chat.works()
    chat.write("И подписи тоже")
    chat.order("step")
    chat.wait(lambda: chat.runtime.taken)
    assert "[Message 2]\nИ подписи тоже" in chat.runtime.taken[0]
    chat.wait(lambda: "edit" not in chat.commands("И подписи тоже"))
    chat.order("completed")
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое"]
    assert "готово" in chat.shown("И подписи тоже").label


def test_a_waiting_message_can_be_changed_and_taken_back(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.write("Третье")
    chat.views.task_edit.setPlainText("Черновик")
    chat.wait(lambda: chat.commands("Второе") == ["edit", "withdraw"])

    chat.click("Второе", "edit")
    assert chat.views.task_edit.toPlainText() == "Второе" and not chat.window.queued_messages.edit_row.isHidden()
    chat.write("Второе, точнее")
    assert chat.views.task_edit.toPlainText() == "Черновик" and chat.window.queued_messages.edit_row.isHidden()
    chat.wait(lambda: chat.shown("Второе, точнее"))
    chat.click("Третье", "withdraw")
    chat.wait(lambda: "отозвано" in chat.shown("Третье").label)

    chat.order("completed", "completed")
    chat.works(requests=2)
    chat.ends()
    assert chat.texts == ["Первое", "Второе, точнее"]


def test_an_edit_that_comes_too_late_stays_in_the_field(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.wait(lambda: chat.commands("Второе") == ["edit", "withdraw"])
    chat.click("Второе", "edit")
    chat.views.task_edit.setPlainText("Второе, точнее")
    chat.order("step")
    chat.wait(lambda: chat.window.queued_messages.edit_row.isHidden())
    assert chat.views.task_edit.toPlainText() == "Второе, точнее"
    assert "уже получил" in chat.views.status_label.text()


def test_stop_takes_back_only_the_begun_message_and_the_person_lets_the_rest_go_on(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.qtbot.mouseClick(chat.views.stop_btn, Qt.MouseButton.LeftButton)
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое"] and not chat.held.isHidden() and chat.views.stop_btn.isHidden()
    assert "отозвано" in chat.shown("Первое").label and chat.views.task_edit.toPlainText() == "Первое"
    assert "ждёт кнопки «Продолжить»" in chat.shown("Второе").label
    chat.go_on()
    chat.works(requests=2)
    assert chat.texts[1] == "Второе" and chat.held.isHidden()
    assert "stopped your work on message 1" in " ".join(chat.runtime.requests[1].metadata["message_notes"])
    assert chat.views.task_edit.toPlainText() == "Первое"  # the draft is not part of the request


def test_a_new_message_lets_a_stopped_queue_go_on_in_order(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.window.stop_task()
    chat.ends()
    chat.write("Третье")
    chat.works(requests=2)
    assert chat.texts[1] == "[Message 2]\nВторое\n\n[Message 3]\nТретье"
    chat.order("completed")
    chat.ends()
    chat.wait(lambda: all("готово" in chat.shown(text).label for text in ("Второе", "Третье")))


def test_the_stop_of_all_agents_holds_the_chat_until_the_person_lifts_it(chat, stop):  # noqa: F811
    row = chat.window.findChild(QWidget, "agentsStoppedRow")
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.qtbot.mouseClick(chat.views.findChild(QWidget, "stopAllAgentsButton"), Qt.MouseButton.LeftButton)
    chat.ends()
    chat.wait(lambda: not row.isHidden())
    chat.write("Третье")
    chat.quiet()
    assert chat.texts == ["Первое"] and chat.held.isHidden() and "отозвано" in chat.shown("Первое").label
    for text in ("Второе", "Третье"):
        assert "ждёт кнопки «Разрешить продолжить»" in chat.shown(text).label
    assert not chat.window.submit_task_text("Из другого окна", input_channel="continuation")
    written()
    row.button.click()
    chat.works(requests=2)
    assert chat.texts[1] == "[Message 2]\nВторое\n\n[Message 3]\nТретье"
    chat.wait(row.isHidden)


def test_a_request_ended_by_the_stop_before_the_window_heard_of_it(chat, stop):  # noqa: F811
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    stop.path.write_text("another program")
    chat.order("cancelled")
    chat.ends()
    chat.wait(lambda: "отозвано" in chat.shown("Первое").label)
    chat.wait(lambda: not chat.window.findChild(QWidget, "agentsStoppedRow").isHidden())
    stop.release()
    chat.works(requests=2)
    assert chat.texts[1] == "Второе"


def test_a_chat_stopped_by_itself_or_idle_starts_nothing_after_the_lift(chat, stop):  # noqa: F811
    stop.stop()
    chat.quiet()
    stop.release()
    chat.quiet()
    assert chat.held.isHidden() and not chat.texts
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.window.stop_task()
    chat.ends()
    stop.stop()
    chat.wait(chat.held.isHidden)  # one row about the stop is enough
    stop.release()
    chat.wait(lambda: not chat.held.isHidden())
    chat.quiet()
    assert chat.texts == ["Первое"]
    chat.go_on()
    chat.works(requests=2)


def test_a_first_message_under_the_stop_waits_in_the_dialogue(chat, stop):  # noqa: F811
    stop.stop()
    chat.write("Первое")
    chat.quiet()
    assert not chat.texts and not chat.views.task_edit.toPlainText()
    assert "Разрешить продолжить" in chat.shown("Первое").label
    stop.release()
    chat.works()
    assert chat.texts == ["Первое"]


def test_taking_back_the_begun_message_ends_its_request_and_the_next_one_starts(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.wait(lambda: chat.commands("Первое") == ["withdraw"])
    chat.click("Первое", "withdraw")
    chat.works(requests=2)
    assert chat.texts[1] == "Второе" and not chat.views.task_edit.toPlainText()


@pytest.mark.parametrize("status", ["failed", "blocked"])
def test_after_a_failure_nothing_starts_by_itself_and_the_same_message_comes_again(chat, status):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.order(status)
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое"] and not chat.held.isHidden() and not chat.views.task_edit.toPlainText()
    chat.go_on()
    chat.works(requests=2)
    assert chat.texts[1] == "[Message 1]\nПервое\n\n[Message 2]\nВторое"
    assert "Message 1 may have reached you before" in " ".join(chat.runtime.requests[1].metadata["message_notes"])


def test_after_a_restart_the_messages_wait_for_the_person(chat, qtbot, tmp_path):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.window.close()
    chat.wait(lambda: not chat.window.is_chat_busy())
    conversation_coordinator().unregister(chat.window)  # the closed program holds its dialogue no longer

    again = Chat(qtbot, tmp_path)
    again.quiet()
    assert not again.held.isHidden() and again.texts == []
    assert "ждёт кнопки «Продолжить»" in again.shown("Второе").label
    again.go_on()
    again.works()
    assert again.texts == ["[Message 1]\nПервое\n\n[Message 2]\nВторое"]


def test_waiting_messages_stay_in_their_dialogue(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.window.stop_task()
    chat.ends()
    first = chat.window.store.session_id
    chat.window.conversations.new()
    assert chat.window.store.session_id != first
    chat.quiet()
    assert chat.held.isHidden() and chat.texts == ["Первое"]
    chat.write("Другое дело")
    chat.works(requests=2)
    chat.order("completed")
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое", "Другое дело"]

    chat.window.conversations.open(first)
    chat.wait(lambda: not chat.held.isHidden())
    assert "ждёт кнопки «Продолжить»" in chat.shown("Второе").label and len(chat.texts) == 2


def test_a_switched_off_agent_starts_nothing(chat):
    chat.write("Первое")
    chat.works()
    chat.write("Второе")
    chat.runtime.settings_manager.set_setting("ai_agent.enabled", False)
    chat.order("completed")
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое"] and not chat.held.isHidden()
    assert "выключен" in chat.window.queued_messages.held_label.text()

    chat.runtime.settings_manager.set_setting("ai_agent.enabled", True)
    chat.window.queued_messages._read_marks()  # as once a minute
    chat.quiet()
    assert chat.texts == ["Первое"] and not chat.held.isHidden()
    chat.window.queued_messages.resume_button.click()
    chat.works(requests=2)
    chat.window.stop_task()
    chat.ends()
    assert chat.views.task_edit.toPlainText() == "Второе"


def test_a_message_never_begins_in_another_project_by_itself(chat, monkeypatch):
    service = conversation_service()
    monkeypatch.setattr(service, "_project", ConversationProject(path="C:/a.json"))
    chat.write("Первое")
    chat.works()
    chat.write("Удали эту рамку")
    service.project = ConversationProject(path="C:/b.json")
    chat.order("completed")
    chat.ends()
    chat.quiet()
    assert chat.texts == ["Первое"] and "другого проекта" in chat.window.queued_messages.held_label.text()
    chat.window.queued_messages.resume_button.click()
    chat.works(requests=2)


def test_a_message_waits_for_the_decision_and_goes_with_the_continuation(
        commands, provider, tmp_path, qtbot):  # noqa: F811
    window, calls = window_for(commands, tmp_path, qtbot), []

    def invoke(call):
        calls.append(json.loads(call.user_prompt))
        if len(calls) == 1:
            text = _choice("canvas.query_elements",
                           {"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})
        elif len(calls) == 2:
            query = calls[-1]["tool_conversation"][-1]["result"]["output"]["query_ref"]
            text = _choice("canvas.delete_elements", {"query_ref": query})
        else:
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text(commands.request.text)
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation" and not window.is_chat_busy(),
                    timeout=30_000)
    pending = window._task_state.pending_action_ids

    window.views.task_edit.setPlainText("И сообщи, сколько осталось")
    qtbot.keyClick(window.views.task_edit, Qt.Key.Key_Return)
    qtbot.wait(150)

    assert len(calls) == 2 and window._task_state.phase == "awaiting_confirmation"
    assert window._task_state.pending_action_ids == pending and len(commands.canvas.elements_cache) == 4
    shown = window.views.transcript_view._messages[-1]
    assert shown.content == "И сообщи, сколько осталось" and "ждёт вашего решения по карточке" in shown.label
    record = next(row for row in window.store.load_actions(limit=30)
                  if row["metadata"].get("phase") == "proposed_action")
    window._approve_action_record(record)
    qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=30_000)
    assert len(calls) == 3 and len(commands.canvas.elements_cache) == 3
    assert calls[2]["task_context"]["task"] == (
        f"[Message 1]\n{commands.request.text}\n\n[Message 2]\nИ сообщи, сколько осталось")
    qtbot.waitUntil(lambda: all(mark.state == "answered"
                                for mark in window.queued_messages.queue.marks().values()), timeout=5_000)


def test_a_picture_goes_with_its_own_message_after_the_work(chat, monkeypatch):
    from ai_agent.chat.transient_images import AgentTransientImage

    frame = AgentTransientImage("frame", 2, 2, bytes([90, 100, 110, 255]) * 4,
                                source={"kind": "canvas_frame", "source_ref": "canvas"})
    chat.runtime.capture_canvas_frame = lambda: frame
    chat.runtime.require_current_canvas_frame = lambda candidate: None
    chat.runtime.settings.context_payload_mode = "text_with_images"
    chat.runtime.settings.allow_images = chat.runtime.settings.allow_artifacts = True
    chat.runtime.settings.require_artifact_consent = True
    asked = []
    monkeypatch.setattr(chat.window, "_ask_artifact_consent", lambda state: asked.append(state) or True)
    chat.write("Первое")
    chat.works()
    chat.views.frame_attachment.capture()
    chat.write("Что здесь?")
    assert len(asked) == 1 and not chat.views.frame_attachment.frames
    chat.write("И подпись")
    chat.order("step")
    chat.wait(lambda: chat.runtime.taken == [""])  # the picture cannot join, and nothing passes it
    chat.order("completed")
    chat.works(requests=2)
    request = chat.runtime.requests[1]
    assert request.transient_images == (frame,) and len(asked) == 1
    assert request.text == "[Message 2]\nЧто здесь?\n\n[Message 3]\nИ подпись"


def test_a_message_from_another_window_goes_with_what_the_person_attached_there(chat, monkeypatch):
    from ai_agent.conversations.service import MessageImage
    from tests.test_feedback_media import png

    chat.runtime.settings.context_payload_mode = "text_with_images"
    chat.runtime.settings.allow_images = chat.runtime.settings.allow_artifacts = True
    chat.runtime.settings.require_artifact_consent = True
    chat.runtime.require_current_canvas_frame = lambda candidate: None
    monkeypatch.setattr(chat.window, "_ask_artifact_consent", lambda state: pytest.fail("they saw the picture there"))
    chat.views.task_edit.setPlainText("Недописанное")
    entry = {"number": 1, "kind": "frame", "label": "Рамка «Вход»", "facts": {"id": "e1"},
             "target": {"kind": "domain", "owner": "selector", "key": "e1", "revision": "", "project_id": "menu"}}
    chat.window.queued_messages.receive("Сдвинь", objects=[entry], images=[MessageImage(png(), "image/png", 3, 2)])
    chat.works()
    (request,) = chat.runtime.requests
    assert request.text.startswith("Сдвинь\n[Objects of this message") and "target" not in request.text
    assert [ref["id"] for ref in request.as_dict()["attachment_context"]["image_refs"]] == [
        image.image_id for image in request.transient_images]
    assert len(request.transient_images) == 1 and chat.views.task_edit.toPlainText() == "Недописанное"
    chat.order("completed")
    chat.ends()
    assert [name for name, _command in chat.shown("Сдвинь").objects] == ["1: Рамка «Вход»", "Картинка 1"]


@pytest.fixture
def region(host, qtbot, tmp_path, monkeypatch):  # noqa: F811
    """The chat of a frame with the executor of these tests."""
    window = host[2](Target())
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    chat = object.__new__(Chat)
    chat.qtbot, chat.window, chat.runtime = qtbot, window, Runtime()
    chat.views, chat.held = window.views, window.queued_messages.held_row
    monkeypatch.setattr(window._chat_execution, "runtime", chat.runtime)
    yield chat
    chat.drain()


def test_the_chat_of_a_frame_takes_messages_while_it_works(region):
    region.write("Найди пластины")
    region.works()
    first = region.runtime.requests[0]
    region.write("И отверстия")
    region.window.runtime.require_current_canvas_frame(first.transient_images[0])  # it still belongs to the work
    region.wait(lambda: "ждёт" in region.shown("И отверстия").label)
    region.order("completed")
    region.works(requests=2)
    second = region.runtime.requests[1]
    assert second.text == "И отверстия" and len(second.transient_images) == 1
    assert second.invocation_context["allowed_actions"] == first.invocation_context["allowed_actions"]
    assert not region.views.frame_attachment.frames


def test_a_repeated_request_neither_piles_up_nor_lets_a_stopped_chat_go_on(region, monkeypatch):
    region.write("Найди пластины")
    region.works()
    region.window._sends_by_itself = True
    for _ in range(3):
        assert region.window.submit_task_text("Измерь пластины")
    messages = [row["content"] for row in region.window.store.load_messages() if row.get("role") == "user"]
    assert messages == ["Найди пластины", "Измерь пластины"]
    region.window.stop_task()
    region.ends()
    region.quiet()
    assert not region.window.submit_task_text("Другой повторяемый запрос")
    region.quiet()
    assert region.texts == ["Найди пластины"] and not region.held.isHidden()


def test_a_task_from_another_part_of_the_program_waits_in_the_dialogue(chat):
    chat.write("Первое")
    chat.works()
    workspace.show_agent_workspace(chat.window, submit_text="Объясни состояние")
    chat.wait(lambda: "ждёт" in chat.shown("Объясни состояние").label)
    assert chat.window.is_chat_busy() and not chat.views.task_edit.toPlainText()


def test_the_compact_chat_does_not_hide_a_half_written_message(qtbot, tmp_path):
    owner = QWidget()
    qtbot.addWidget(owner)
    chat = Chat(qtbot, tmp_path)
    compact = chat.window._compact_chat
    compact._selector_owner = lambda: owner
    compact._show_actions = lambda: True
    asked = []
    compact._bind_owner = lambda _owner: asked.append(True) or pytest.fail("The window was hidden")
    owner.show()
    chat.views.task_edit.setPlainText("Ещё не доп")
    compact._compact_window(manual=False)
    assert not asked and not compact.compact
