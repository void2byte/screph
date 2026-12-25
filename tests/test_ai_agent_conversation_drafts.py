"""Conversation navigation keeps local drafts without restoring task authority."""

from unittest.mock import Mock
from types import SimpleNamespace

import pytest

from ai_agent.chat.transient_images import AgentImageError, AgentTransientImage
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from llm.core.connections import LLMConnectionService


def test_switch_restores_each_conversation_text_and_images(tmp_path, monkeypatch, qtbot):
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *_, **__: [])
    runtime = _FakeWorkspaceActionRuntime()
    runtime._attachments = {}
    runtime.action_router = SimpleNamespace(adapters={})
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
    first_image = AgentTransientImage("first", 1, 1, b"\xff\x00\x00\xff")
    second_image = AgentTransientImage("second", 1, 1, b"\x00\xff\x00\xff")
    runtime.capture_canvas_frame = lambda: first_image
    window = AgentWorkspaceWindow(runtime=runtime,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    cancel = Mock(wraps=window._chat_execution.cancel)
    monkeypatch.setattr(window._chat_execution, "cancel", cancel)
    first = window.store.session_id
    window.views.task_edit.setPlainText("First unsent task")
    window.views.frame_attachment.capture()

    window.conversations.new()
    second = window.store.session_id
    assert second != first
    assert window.views.task_edit.toPlainText() == ""
    assert window.views.frame_attachment.frames == ()
    cancel.assert_called_once()
    window.views.task_edit.setPlainText("Second unsent task")
    runtime.capture_canvas_frame = lambda: second_image
    window.views.frame_attachment.capture()

    window.conversations.open(first)
    assert window.views.task_edit.toPlainText() == "First unsent task"
    assert window.views.frame_attachment.snapshot_draft() == (first_image,)
    assert not window.views.frame_attachment.thumbnail.pixmap().isNull()
    assert not window.store.load_messages()
    assert window._task_state.phase == "idle"
    assert "First unsent task" not in (tmp_path / "ui.json").read_text(encoding="utf-8")

    # Restored images still pass through the ordinary freshness admission.
    runtime.require_current_canvas_frame = Mock(side_effect=AgentImageError("canvas.frame_stale"))
    with pytest.raises(ValueError):
        window.views.frame_attachment.consent_context({})
    runtime.require_current_canvas_frame.assert_called_once_with(first_image)

    window.views.task_edit.clear()
    window.views.frame_attachment.clear()
    window.conversations.open(second)
    assert window.views.task_edit.toPlainText() == "Second unsent task"
    assert window.views.frame_attachment.frames == (second_image,)
    window.conversations.open(first)
    assert window.views.task_edit.toPlainText() == ""
    assert window.views.frame_attachment.frames == ()


def test_restoring_attachment_cancels_pending_sequence_decode(qtbot):
    from threading import Event
    from types import SimpleNamespace
    from ai_agent.ui.frame_attachment import AgentFrameAttachment

    widget = AgentFrameAttachment(SimpleNamespace())
    qtbot.addWidget(widget)
    image = AgentTransientImage("draft", 1, 1, b"\x00\x00\x00\xff")
    cancelled = Event()
    widget._sequence_cancelled = cancelled
    widget._sequence_loading = True
    generation = widget._sequence_generation
    widget.restore_draft((image,))
    assert cancelled.is_set()
    widget._sequence_decoded(generation, (), "late result")
    assert widget.frames == (image,)
    assert widget.snapshot_draft() == (image,)
