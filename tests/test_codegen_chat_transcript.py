from PySide6.QtCore import QUrl

from ide_interaction.codegen.gui.chat.transcript import ChatTranscript
from ui_common.agent_chat.transcript_view import ChatTranscriptView


def test_chat_transcript_keeps_answer_readable_and_activity_collapsed(qapp):
    view = ChatTranscriptView()
    transcript = ChatTranscript()
    transcript.append_to_view(view, label="User", text="Build login flow")
    transcript.append_to_view(view, label="Builder", text="**Done**\n\n- Login\n- Logout")
    transcript.append_to_view(view, label="Builder", text="Reading project", kind="tool_call")
    transcript.append_to_view(view, label="Builder", text="private activity detail", kind="tool_call")
    plain = view.toPlainText()
    assert "Build login flow" in plain and "Screph Code" in plain
    assert "Done" in plain and "**Done**" not in plain
    assert "private activity detail" not in plain
    assert len(view._messages) == 3
    view.anchorClicked.emit(QUrl("screph-chat:toggle/codegen-2"))
    assert "private activity detail" in view.toPlainText()


def test_task_update_metadata_is_available_on_disclosure(qapp):
    view = ChatTranscriptView()
    transcript = ChatTranscript()
    transcript.append_to_view(view, label="Задачи", text="План обновлён\nСекретная деталь",
                              kind="task_update", meta={"tool_name": "task_tracker"})
    assert "План обновлён" in view.toPlainText()
    assert "task_tracker" not in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:toggle/codegen-0"))
    assert "task_tracker" in view.toPlainText()
    assert "Секретная деталь" in view.toPlainText()


def test_errors_are_visible_and_not_collapsed(qapp):
    view = ChatTranscriptView()
    transcript = ChatTranscript()
    transcript.append_to_view(view, label="Error", text="Не удалось открыть файл", kind="agent_error")
    assert "Не удалось открыть файл" in view.toPlainText()
    assert not view._messages[0].collapsed


def test_retranslate_preserves_history_and_message_identity(qapp):
    view = ChatTranscriptView()
    transcript = ChatTranscript()
    transcript.add(role="user", content="Question")
    transcript.append_to_view(view, label="User", text="Question")
    transcript.append_to_view(view, label="Runtime", text="Running\nDetails")
    view.anchorClicked.emit(QUrl("screph-chat:toggle/codegen-1"))
    transcript.retranslate_view(view)
    assert "Details" in view.toPlainText()
    assert transcript.messages == [{"role": "user", "content": "Question"}]


def test_final_answer_folds_turn_but_keeps_unanswered_questions_visible(qapp):
    view = ChatTranscriptView()
    transcript = ChatTranscript()
    transcript.append_to_view(view, label="User", text="Task one")
    transcript.append_to_view(view, label="Builder", text="Inspecting files", kind="tool_call")
    transcript.append_to_view(view, label="Question", text="Select target?", kind="action_request",
                              meta={"request_id": "target"})
    transcript.append_to_view(view, label="Builder", text="Ready", kind="final_answer")
    assert "Ready" in view.toPlainText() and "Select target?" in view.toPlainText()
    assert "Inspecting files" not in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:activity/codegen-3"))
    assert "Inspecting files" in view.toPlainText()
    transcript.retranslate_view(view)
    assert "Inspecting files" in view.toPlainText()
    transcript.append_to_view(view, label="User", text="Task two")
    transcript.append_to_view(view, label="Builder", text="Second progress", kind="tool_call")
    transcript.append_to_view(view, label="Builder", text="Second result", kind="final_answer")
    assert "Ready" in view.toPlainText() and "Second result" in view.toPlainText()
    assert "Second progress" not in view.toPlainText()
