from ide_interaction.codegen.agent_core import run_openhands_backend_execute_smoke


def test_openhands_backend_execute_smoke_success_path():
    result = run_openhands_backend_execute_smoke()

    assert result.success is True
    assert result.text == "openhands backend smoke ok"
    assert result.runtime_backend == "openhands"
    assert result.progress_events == ("Builder: screph_command",)
    assert result.step_count == 1
    assert result.conversation_closed is True
    assert result.conversation_paused is False
    assert result.request_context_source == "structured_openhands"
    assert "Structured context:" in result.message_preview
    assert "current_folder:" in result.message_preview
    assert "Screph context tool:" in result.message_preview
    assert "active_file: main.py" in result.message_preview
    assert "selection_chars: 5" in result.message_preview
    assert "unsaved_buffer_dirty: true" in result.message_preview
    assert "attachments_count: 1" in result.message_preview
    assert "preview_text:\nhello from note" not in result.message_preview
    assert "History:" in result.message_preview


def test_openhands_backend_execute_smoke_cancel_path():
    result = run_openhands_backend_execute_smoke(cancel_on_event=True)

    assert result.success is False
    assert result.details == "Отменено пользователем"
    assert result.runtime_backend == "openhands"
    assert result.conversation_closed is True
    assert result.conversation_paused is True
