"""The pending image preview and retry use frozen descriptors after draft edits."""

from types import SimpleNamespace

from auth.chat.session import SupportChatSession
from auth.chat.context_panel import ContextDeliveryPanel
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft

from test_feedback_media import SUPPORT, media_draft


def test_pending_media_restart_retry_and_preview_ignore_edited_draft(qtbot, tmp_path, monkeypatch):
    base = "https://example.invalid"
    draft, blobs = media_draft(tmp_path)
    descriptor = draft.media[0]
    delivery = DeliveryStore(tmp_path / "pending.json")
    def session(value):
        owner = SupportChatSession(auth_manager=SimpleNamespace(is_logged_in=lambda: False),
            settings_manager=None, draft=value, delivery_store=delivery)
        owner.review_draft_for_current_account()
        owner._on_thread_loaded({"messages": [], "context_media_support": SUPPORT})
        monkeypatch.setattr(owner.controller, "submit_context", lambda submission: None)
        return owner
    owner = session(draft)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner._on_error("chat.submit-context-media", {"code": "timeout"})
    owner.draft.remove(descriptor.observation_id)
    owner.draft.set_text("Unrelated new message")
    changed = FeedbackDraft.from_dict(owner.draft.to_dict())
    owner.cleanup()
    owner = session(changed)
    assert owner.pending_context_submission.wire_bytes == frozen.wire_bytes
    panel = ContextDeliveryPanel(owner)
    qtbot.addWidget(panel)
    selected = []
    panel.media_preview_requested.connect(selected.append)
    panel.media_preview.click()
    assert selected == [descriptor]
    assert blobs.read(selected[0])
    assert owner.retry_pending_context()
    assert owner.pending_context_submission.wire_bytes == frozen.wire_bytes
    wire = frozen.wire
    owner.controller.context_submitted.emit({"receipt": {"schema": "feedback-receipt.v1",
        "key": wire["idempotency_key"], "sha256": wire["sha256"], "recipient_scope": wire["recipient_scope"],
        "status": "accepted", "thread_id": 1, "message_id": 1}, "thread": {"messages": []}})
    assert owner.pending_context_submission is None
    assert owner.draft.text == "Unrelated new message"
    owner.cleanup()


def test_old_helper_never_receives_media_command(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QProcess
    draft, _ = media_draft(tmp_path)
    owner = SupportChatSession(auth_manager=SimpleNamespace(is_logged_in=lambda: False), settings_manager=None,
        draft=draft, delivery_store=DeliveryStore(tmp_path / "pending.json"))
    controller = owner.controller
    controller._process = SimpleNamespace(state=lambda: QProcess.ProcessState.Running)
    controller._helper_ready = True
    controller._helper_capabilities = {"chat.submit-context"}
    controller._queued_commands = [{"id": "media", "operation": "chat.submit-context-media", "payload": {}}]
    writes = []
    monkeypatch.setattr(controller, "_write_raw_command", writes.append)
    controller._flush_outgoing_queue()
    assert writes == []
    controller._process = None
    owner.cleanup()
