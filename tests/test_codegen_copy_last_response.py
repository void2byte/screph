"""The Screph Code chat menu copies the latest stored agent response."""
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from ide_interaction.codegen.gui.chat.transcript import ChatTranscript
from ide_interaction.codegen.gui.codegen_widget import CodegenWidget


def test_copy_last_response_uses_latest_assistant_message(qtbot):
    transcript = ChatTranscript()
    transcript.add(role="user", content="First task")
    transcript.add(role="assistant", content="First answer")
    transcript.add(role="assistant", content="Second answer")
    transcript.add(role="user", content="Next task")
    clipboard = QApplication.clipboard()
    clipboard.setText("previous")

    CodegenWidget._copy_last_assistant_message(SimpleNamespace(_chat=transcript))

    assert clipboard.text() == "Second answer"


def test_copy_last_response_keeps_clipboard_without_an_answer(qtbot):
    transcript = ChatTranscript()
    transcript.add(role="user", content="First task")
    clipboard = QApplication.clipboard()
    clipboard.setText("previous")

    CodegenWidget._copy_last_assistant_message(SimpleNamespace(_chat=transcript))

    assert clipboard.text() == "previous"
