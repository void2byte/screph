from PySide6.QtWidgets import QWidget
from types import SimpleNamespace

import pytest

from ide_interaction.codegen.gui.agent_chat_controller import AgentChatState, CodegenAgentChatController
from ui_common.agent_chat.transcript_view import ChatTranscriptView, TranscriptMessage


class _StreamingHost(QWidget):
    def __init__(self):
        super().__init__()
        self.chat_view = ChatTranscriptView(self)
        self.controller = CodegenAgentChatController.__new__(CodegenAgentChatController)
        self.controller.state = AgentChatState()
        self.controller._chat_view = self.chat_view
        self.controller._history_controller = None


def test_streaming_answer_uses_same_transcript_as_history(qapp, qtbot):
    host = _StreamingHost()
    host.chat_view.append_message(TranscriptMessage("user-1", "user", "Вы", "Question"))
    host.controller.on_token("hel")
    host.controller.on_token("lo")
    qtbot.waitUntil(lambda: "hello" in host.chat_view.toPlainText())
    assert host.controller.streamed_response_text == "hello"
    assert "Question" in host.chat_view.toPlainText()
    assert "hello" in host.chat_view.toPlainText()
    host.chat_view.clear_streaming()
    host.chat_view.append_message(TranscriptMessage("answer-1", "assistant", "Агент", "hello"))
    assert host.chat_view.toPlainText().count("hello") == 1


def test_streamed_html_is_literal_but_markdown_is_formatted(qapp, qtbot):
    host = _StreamingHost()
    host.controller.on_token("<h1>example.py</h1>\n\n**strong**")
    qtbot.waitUntil(lambda: "strong" in host.chat_view.toPlainText())
    assert "<h1>example.py</h1>" in host.chat_view.toPlainText()
    assert "strong" in host.chat_view.toPlainText()
    assert "**strong**" not in host.chat_view.toPlainText()


def test_cancellation_keeps_partial_response_in_history(qapp):
    from ide_interaction.codegen.agent_ide import CodegenWorkerResult
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript

    host = _StreamingHost()
    controller = host.controller
    controller._translate = lambda text: text
    controller._backend_combo = controller._model_combo = None
    controller._chat = ChatTranscript()
    controller._ports = SimpleNamespace(get_task_controller=lambda: None, save_project_state=lambda: None,
                                       set_status=lambda *args, **kwargs: None)
    controller._task_manager = SimpleNamespace(clear_worker=lambda _: None)
    controller._task_ui = SimpleNamespace(set_busy=lambda _: None)
    controller._action_requests_panel = SimpleNamespace(refresh=lambda: None)
    controller.on_token("Partial useful answer")
    controller.on_finished(CodegenWorkerResult.failed("Отменено пользователем"))
    assert host.chat_view.toPlainText().count("Partial useful answer") == 1
    assert controller._chat.messages == [{"role": "assistant", "content": "Partial useful answer"}]


def test_failed_verification_shows_native_blocker_and_keeps_failed_status(qapp, caplog):
    from ide_interaction.codegen.agent_ide import CodegenWorkerResult
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript

    host = _StreamingHost()
    controller = host.controller
    controller._translate = lambda text: text
    controller._backend_combo = controller._model_combo = None
    controller._chat = ChatTranscript()
    controller._ports = SimpleNamespace(get_task_controller=lambda: None, save_project_state=lambda: None,
                                       set_status=lambda *args, **kwargs: None)
    controller._task_manager = SimpleNamespace(clear_worker=lambda _: None)
    controller._task_ui = SimpleNamespace(set_busy=lambda _: None)
    controller._action_requests_panel = SimpleNamespace(refresh=lambda: None)
    controller._result_presenter = SimpleNamespace(present=lambda _: pytest.fail("Failed turn presented as success"))
    answer = "Package is outside this workspace; no files changed."
    error = "verification target does not exist: main.py"
    controller.on_token(answer)
    controller.on_finished(CodegenWorkerResult.failed(error, payload={"text": answer}))

    assert "llm.response failed" in caplog.text
    assert error not in caplog.text and answer not in caplog.text
    visible = host.chat_view.toPlainText()
    assert visible.count(answer) == 1 and visible.count(error) == 1
    assert visible.index(answer) < visible.index(error)
    assert controller._chat.messages == [{"role": "assistant", "content": answer}]
