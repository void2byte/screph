from types import SimpleNamespace
import pytest

from PySide6.QtCore import QObject, Qt, Signal

from auth.chat.session import SupportChatSession
from auth.chat.widget import DeveloperSupportChatWidget
from feedback.draft import FeedbackDraft, MAX_TEXT
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


@pytest.fixture(autouse=True)
def isolated_feedback_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    # Route credentials belong to SecureStorage in production; these widget
    # tests use one isolated stable identity without touching the OS keyring.
    identities = {}

    class TestGuestIdentities:
        def get_or_create(self, origin):
            return identities.setdefault(origin, "a" * 32)

    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", TestGuestIdentities)


def _owners():
    values = {}
    settings = SimpleNamespace(
        get_setting=lambda key, default="": values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None,
    )
    auth = SimpleNamespace(access_token="")
    auth.get_access_token_for_origin = lambda _origin: auth.access_token
    return auth, settings


def _observation():
    return Observation(
        id="observation-1", target=TargetRef("ui", "main", "button"),
        surface_id="main", captured_at="2026-09-26T00:00:00Z", label="Button",
        rect=Rect(0, 0, 10, 10),
        properties_json='{"kind":"button","enabled":true}',
    )


def _session_views(qtbot, monkeypatch):
    auth, settings = _owners()
    session = SupportChatSession(auth_manager=auth, settings_manager=settings)
    controller = session.controller
    starts = []
    stops = []
    monkeypatch.setattr(controller, "start_polling", lambda: starts.append(True))
    monkeypatch.setattr(controller, "stop_polling", lambda: stops.append(True))
    monkeypatch.setattr(controller, "_ensure_process", lambda: None)
    monkeypatch.setattr(controller, "_flush_outgoing_queue", lambda: None)
    first = DeveloperSupportChatWidget(
        auth_manager=auth, settings_manager=settings, session=session,
    )
    second = DeveloperSupportChatWidget(
        auth_manager=auth, settings_manager=settings, session=session,
    )
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    return session, first, second, starts, stops


def test_two_views_share_controller_and_poll_only_while_visible(qtbot, monkeypatch):
    session, first, second, starts, stops = _session_views(qtbot, monkeypatch)
    try:
        assert first.controller is second.controller is session.controller
        assert starts == []
        assert session.controller._process is None

        first.show()
        second.show()
        assert len(starts) == 1
        first.hide()
        assert stops == []
        first.cleanup()
        assert stops == []
        second.hide()
        assert len(stops) == 1
    finally:
        second.cleanup()
        session.cleanup()


def test_shared_draft_syncs_and_recreated_view_restores_thread(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.message_edit.setPlainText("Shared message")
        assert session.draft.text == second.message_edit.toPlainText() == "Shared message"
        session.controller.thread_loaded.emit({"messages": [{"id": 1, "body": "Earlier"}]})
        second.cleanup()
        second.close()

        third = DeveloperSupportChatWidget(
            auth_manager=first.auth_manager,
            settings_manager=first.settings_manager,
            session=session,
        )
        qtbot.addWidget(third)
        try:
            assert third.message_edit.toPlainText() == "Shared message"
            assert third._current_thread == session.thread
            assert third.messages_layout.count() == 2
            third.message_edit.setPlainText("Updated")
            assert first.message_edit.toPlainText() == "Updated"
        finally:
            third.cleanup()
    finally:
        first.cleanup()
        session.cleanup()


def test_send_error_preserves_draft(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    warnings = []
    monkeypatch.setattr("auth.chat.widget.notifications.warning", lambda *_args: warnings.append(True))
    try:
        first.message_edit.setPlainText("Please help")
        qtbot.mouseClick(first.send_button, Qt.MouseButton.LeftButton)
        assert len(session.controller._queued_commands) == 1
        session.controller.error_occurred.emit("chat.send", {"code": "network_error", "message": "Offline"})
        session.controller._set_busy(False)
        assert session.draft.text == "Please help"
        assert second.message_edit.toPlainText() == "Please help"
        assert len(warnings) == 1
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_accepted_send_clears_shared_draft_only_if_unchanged(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.message_edit.setPlainText("Please help")
        qtbot.mouseClick(first.send_button, Qt.MouseButton.LeftButton)
        session.controller.message_sent.emit({"messages": []})
        assert session.draft.text == ""
        assert first.message_edit.toPlainText() == second.message_edit.toPlainText() == ""

        for pending in session.controller._pending.values():
            pending["timer"].stop()
        session.controller._pending.clear()
        session.controller._set_busy(False)
        second.message_edit.setPlainText("Next message")
        qtbot.mouseClick(second.send_button, Qt.MouseButton.LeftButton)
        session.set_draft_text("Edited while pending")
        session.controller.message_sent.emit({"messages": []})
        assert session.draft.text == "Edited while pending"
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_context_draft_cannot_be_sent_by_legacy_transport(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.message_edit.setPlainText("Context message")
        session.add_observations([_observation()])
        assert not first.send_button.isEnabled()
        assert not second.send_button.isEnabled()
        assert "контекста" in first.send_button.toolTip()
        first._send_message()  # Ctrl+Enter also reaches this guard.
        assert not session.controller._queued_commands
        assert session.draft.text == "Context message"
        assert len(session.draft.observations) == 1
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_auth_scope_requires_explicit_draft_review(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.message_edit.setPlainText("Old recipient")
        first.auth_manager.access_token = "profile-token"
        session.set_account_state({"logged_in": True, "user_id": "user-2"})
        assert session.scope_review_required
        assert not first.send_button.isEnabled()
        assert not second.send_button.isEnabled()
        assert session.draft.text == "Old recipient"
        session.review_draft_for_current_account()
        assert first.send_button.isEnabled()
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_late_old_scope_response_cannot_replace_new_thread_or_clear_draft(qtbot, monkeypatch):
    session, first, second, starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.show()
        session.set_draft_text("For guest")
        session.controller._set_busy(True)
        first.auth_manager.access_token = "profile-token"
        session.set_account_state({"logged_in": True, "username": "alice"})
        assert session.scope_review_required
        session.controller.thread_loaded.emit({"messages": [{"id": "old"}]})
        session.controller.message_sent.emit({"messages": [{"id": "old"}]})
        assert session.thread is None
        assert first._current_thread is None
        assert second._current_thread is None
        assert session.draft.text == "For guest"
        session.controller._set_busy(False)
        assert len(starts) == 2
        session.review_draft_for_current_account()
        session.set_account_state({"logged_in": True, "username": "bob"})
        assert session.scope_review_required
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_new_view_inherits_suspended_state(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    monkeypatch.setattr("auth.chat.widget.notifications.warning", lambda *_args: None)
    try:
        session.controller.error_occurred.emit(
            "chat.fetch", {"code": "unauthorized", "message": "Sign in", "should_suspend_polling": True},
        )
        third = DeveloperSupportChatWidget(
            auth_manager=first.auth_manager, settings_manager=first.settings_manager,
            session=session,
        )
        qtbot.addWidget(third)
        try:
            assert session.polling_suspended
            assert not third.message_edit.isEnabled()
            assert not third.send_button.isEnabled()
        finally:
            third.cleanup()
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_real_auth_signal_guards_persisted_draft_and_disconnects(qtbot, monkeypatch):
    class Auth(QObject):
        account_updated = Signal(dict)

        def __init__(self):
            super().__init__()
            self.logged_in = False

        def is_logged_in(self):
            return self.logged_in

        def get_access_token_for_origin(self, _origin):
            return "profile-token" if self.logged_in else ""

    auth = Auth()
    _unused, settings = _owners()
    draft = FeedbackDraft(text="Restored message")
    session = SupportChatSession(auth_manager=auth, settings_manager=settings, draft=draft)
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    monkeypatch.setattr(session.controller, "stop_polling", lambda: None)
    view = DeveloperSupportChatWidget(
        auth_manager=auth, settings_manager=settings, session=session,
    )
    qtbot.addWidget(view)
    try:
        assert session.scope_review_required
        assert not view.send_button.isEnabled()
        auth.logged_in = True
        # The simple auth path emits user_info without a logged_in key.
        auth.account_updated.emit({"username": "alice", "status": "success"})
        assert session.scope_review_required
        assert view.review_scope_action.isVisible()
        assert draft.text == "Restored message"
        assert session._auth_scope == (session.controller.base_url, "profile", "alice")
        session.review_draft_for_current_account()
        assert view.send_button.isEnabled()

        auth.account_updated.emit({"logged_in": False, "status": "error"})
        assert session._auth_scope == (session.controller.base_url, "profile", "alice")
        assert not session.scope_review_required
        auth.account_updated.emit({"logged_in": True, "username": "bob", "status": "success"})
        assert session.scope_review_required
        assert not view.send_button.isEnabled()
    finally:
        view.cleanup()
        session.cleanup()
    auth.account_updated.emit({"logged_in": False, "status": "logged_out"})
    assert session._auth_scope == (session.controller.base_url, "profile", "bob")


def test_over_limit_text_rejected_without_truncating_shared_draft(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    try:
        first.message_edit.setPlainText("Safe draft")
        first.message_edit.setPlainText("x" * (MAX_TEXT + 1))
        assert first.message_edit.toPlainText() == "Safe draft"
        assert second.message_edit.toPlainText() == "Safe draft"
        assert session.draft.text == "Safe draft"
        assert "не принято" in first.status_label.text()
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_synchronous_acceptance_keeps_success_state(qtbot, monkeypatch):
    session, first, second, _starts, _stops = _session_views(qtbot, monkeypatch)
    monkeypatch.setattr(
        session.controller, "send_message",
        lambda *_args, **_kwargs: session.controller.message_sent.emit({"messages": []}),
    )
    try:
        first.message_edit.setPlainText("Immediate reply")
        qtbot.mouseClick(first.send_button, Qt.MouseButton.LeftButton)
        assert session.draft.text == ""
        assert "отправлено" in first.status_label.text().lower()
        assert first.message_edit.isEnabled()
        assert second.message_edit.toPlainText() == ""
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()
