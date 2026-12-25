from PySide6.QtCore import QUrl

from ai_agent.chat.transcript import transcript_messages
from ui_common.agent_chat.transcript_view import ChatTranscriptView


def test_task_activity_folds_only_after_terminal_response_and_restores_from_history(qtbot):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    messages = [
        {"id": "user", "role": "user", "content": "Do the task"},
        {"id": "proposal", "role": "assistant", "content": "Review the change",
         "metadata": {"task_memory": {"phase": "awaiting_confirmation"},
                      "activity_text": "Reading inputs"}},
        {"id": "applied", "role": "assistant", "content": "Change applied"},
        {"id": "response", "role": "user", "content": "Use that image",
         "metadata": {"input_channel": "question_response"}},
    ]
    view.set_messages(transcript_messages(messages))
    assert "Review the change" in view.toPlainText()
    assert "Change applied" in view.toPlainText()
    messages.append({"id": "final", "role": "assistant", "content": "Task complete",
                     "metadata": {"task_memory": {"phase": "completed"},
                                  "activity_text": "Checking result"}})
    view.set_messages(transcript_messages(messages))
    assert "Task complete" in view.toPlainText()
    assert "Change applied" not in view.toPlainText()
    assert "Review the change" not in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:activity/final"))
    assert all(text in view.toPlainText() for text in (
        "Reading inputs", "Review the change", "Change applied", "Checking result", "Task complete"))
    view.set_messages(transcript_messages(messages))
    assert "Change applied" in view.toPlainText()
    assert messages[1]["content"] == "Review the change"
    messages.extend([
        {"id": "user2", "role": "user", "content": "Another task"},
        {"id": "question", "role": "assistant", "content": "Which image?",
         "metadata": {"task_memory": {"phase": "awaiting_confirmation"}}},
    ])
    view.set_messages(transcript_messages(messages))
    assert "Task complete" in view.toPlainText() and "Which image?" in view.toPlainText()
