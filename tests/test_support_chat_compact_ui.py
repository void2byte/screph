"""Compact header and draft action entry point of the support chat."""

from types import SimpleNamespace

from PySide6.QtWidgets import QLabel, QToolButton

from auth.chat.session import SupportChatSession
from auth.chat.widget import DeveloperSupportChatWidget


def test_header_keeps_full_status_and_description_at_dialog_width(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    values = {}
    settings = SimpleNamespace(
        get_setting=lambda key, default=None: values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None,
    )
    session = SupportChatSession(auth_manager=None, settings_manager=settings)
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    widget = DeveloperSupportChatWidget(
        auth_manager=None, settings_manager=settings, session=session,
    )
    qtbot.addWidget(widget)
    try:
        widget.resize(680, 690)
        widget.show()
        long_status = "Состояние чата: " + "подключение к выбранному серверу " * 5
        widget._set_status(long_status)
        qtbot.waitUntil(lambda: widget.status_label.width() > 0)

        labels = (widget.header_title, widget.mode_label, widget.status_label)
        assert max(label.geometry().center().y() for label in labels) - min(
            label.geometry().center().y() for label in labels
        ) < widget.header_title.height()
        assert widget.chat_group.layout().indexOf(widget.delivery_panel) == 1
        assert widget.mode_label.text() in widget.mode_label.toolTip()
        assert widget.mode_label.accessibleDescription() in widget.mode_label.toolTip()
        assert "гостевой раздел" in widget.mode_label.toolTip()
        assert widget.status_label.text() == long_status
        assert widget.status_label.toolTip() == long_status
        assert widget.status_label.accessibleName() == long_status
        assert QLabel.text(widget.status_label).endswith("…")
        assert widget.minimumSizeHint().width() <= 680
    finally:
        widget.cleanup()
        session.cleanup()


def test_draft_menu_review_action_retains_scope_guard(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    values = {}
    settings = SimpleNamespace(
        get_setting=lambda key, default=None: values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None,
    )
    session = SupportChatSession(auth_manager=None, settings_manager=settings)
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    widget = DeveloperSupportChatWidget(
        auth_manager=None, settings_manager=settings, session=session,
    )
    qtbot.addWidget(widget)
    try:
        widget.show()
        assert widget.draft_actions_button.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
        assert widget.draft_actions_button.menu() is widget.draft_actions_menu
        assert not widget.review_scope_action.isVisible()
        widget.message_edit.setPlainText("Черновик")
        widget.server_selector.setCurrentIndex(widget.server_selector.findData("local"))
        assert session.scope_review_required
        assert widget.review_scope_action.isVisible()
        assert not widget.send_button.isEnabled()
        widget.review_scope_action.trigger()
        assert not session.scope_review_required
        assert not widget.review_scope_action.isVisible()
        assert widget.send_button.isEnabled()
    finally:
        widget.cleanup()
        session.cleanup()
