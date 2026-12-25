from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt

from auth.chat.guest_identity import GuestIdentityStore
from auth.chat.widget import DeveloperSupportChatWidget
from utils.secret_types import SecretReadResult
from utils.secure_storage import SecureStorage


@pytest.fixture(autouse=True)
def isolated_feedback_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    class MemorySecrets:
        values = {}

        def read(self, key):
            return (SecretReadResult.found(self.values[key]) if key in self.values
                    else SecretReadResult.missing())

        def set(self, key, value):
            self.values[key] = value
            return True

        def delete(self, key):
            self.values.pop(key, None)
            return True

    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: GuestIdentityStore(
        SecureStorage(namespace="support_chat_guest", backend=MemorySecrets()),
        lock_path=tmp_path / "guest.lock"))


def test_unchanged_support_chat_messages_do_not_require_render():
    widget_state = SimpleNamespace(
        _current_thread={
            "messages": [{"id": 1, "body": "same"}],
            "server_metadata": {"request_id": "old"},
        }
    )
    refreshed = {
        "messages": [{"id": 1, "body": "same"}],
        "server_metadata": {"request_id": "new"},
    }

    assert not DeveloperSupportChatWidget._messages_changed(widget_state, refreshed)


def test_changed_support_chat_messages_require_render():
    widget_state = SimpleNamespace(
        _current_thread={"messages": [{"id": 1, "body": "old"}]}
    )
    refreshed = {"messages": [{"id": 1, "body": "new"}]}

    assert DeveloperSupportChatWidget._messages_changed(widget_state, refreshed)


@pytest.mark.parametrize("has_auth_manager", [False, True])
def test_guest_chat_button_queues_message_and_reuses_guest_key(qtbot, monkeypatch, has_auth_manager):
    settings = {}
    manager = SimpleNamespace(
        get_setting=lambda key, default="": settings.get(key, default),
        set_setting=lambda key, value: settings.update({key: value}) is None,
    )
    auth_manager = SimpleNamespace(is_logged_in=lambda: False) if has_auth_manager else None
    widget = DeveloperSupportChatWidget(auth_manager=auth_manager, settings_manager=manager)
    qtbot.addWidget(widget)
    controller = widget.controller
    # Exercise the UI and controller, stopping at the IPC transport boundary.
    monkeypatch.setattr(controller, "_ensure_process", lambda: None)
    monkeypatch.setattr(controller, "_flush_outgoing_queue", lambda: None)
    try:
        widget.message_edit.setPlainText("Guest feedback")
        assert widget.send_button.isEnabled()
        qtbot.mouseClick(widget.send_button, Qt.MouseButton.LeftButton)
        [command] = controller._queued_commands
        assert command["operation"] == "chat.send"
        auth = command["payload"]["auth"]
        assert auth["mode"] == "guest"
        assert len(auth["guest_token"]) == 32
        assert controller._build_auth_context() == auth
        assert "access_token" not in auth
    finally:
        widget.cleanup()
