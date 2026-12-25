"""Inline feedback links and existing chat remain reachable in a short viewport."""

from PySide6.QtWidgets import QPushButton

from application_test_lab.feedback_fixture import GuestSettings
from auth.chat.session import SupportChatSession
from feedback.delivery_store import DeliveryStore
from feedback.store import FeedbackStore
from gui.feedback.workspace import FeedbackWorkspace
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


def test_short_feedback_window_exposes_all_controls_by_scrolling(qtbot, tmp_path, monkeypatch):
    workspace = FeedbackWorkspace(GuestSettings("a" * 32), store=FeedbackStore(tmp_path / "draft.json"))
    session = SupportChatSession(auth_manager=None, settings_manager=workspace.settings_manager,
                                 draft=workspace.draft, delivery_store=DeliveryStore(tmp_path / "pending.json"))
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    workspace._session = session
    workspace._support = (None, True)
    workspace.draft.add_observations((Observation("one", TargetRef("ui", "main", "button"), "main",
        "2026-09-26T00:00:00Z", "Test button", Rect(0, 0, 10, 10), '{"kind":"button","enabled":true}'),))
    try:
        workspace.show_review()
        dialog = workspace._dialog
        dialog.set_recipient("support")
        from application_test_lab.context_help import DemoHelpButton
        assert [item for item in dialog.findChildren(DemoHelpButton) if item.isVisible()] == [dialog.chat.demonstration_help_button]
        assert dialog.demo_help is dialog.chat.demonstration_help_button
        qtbot.addWidget(dialog)
        dialog.resize(900, 600)
        dialog.fit_to_available_screen()
        qtbot.waitExposed(dialog)
        assert dialog.height() <= 600
        assert dialog.screen().availableGeometry().contains(dialog.frameGeometry())
        qtbot.wait(10)
        assert dialog.chat.message_edit.isVisible()
        assert "screph-context:one" in workspace.draft.text
        for button in dialog.findChildren(QPushButton):
            if button.isVisible():
                dialog.ensure_control_visible(button)
                point = button.mapTo(dialog, button.rect().center())
                assert dialog.childAt(point) is button, button.text()
        dialog.ensure_control_visible(dialog.chat.message_edit)
        assert dialog.chat.message_edit.isVisible()
        assert dialog.height() <= 600
    finally:
        workspace.cleanup()
