"""Draft menu commands reach the same workspace in both support views."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QPushButton

from feedback.store import FeedbackStore
from gui.feedback.workspace import FeedbackWorkspace


@pytest.mark.parametrize("online", [False, True])
def test_draft_commands_share_one_menu(qtbot, tmp_path, monkeypatch, online):
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "draft.json"))
    saved = []
    monkeypatch.setattr(workspace, "save", lambda: saved.append(workspace.draft.text))
    if online:
        from auth.chat.controller import SupportChatController

        monkeypatch.setattr(SupportChatController, "start_polling", lambda self: None)
        workspace.configure_support(None, available=True)
    try:
        workspace.draft.set_text("A suggestion")
        workspace.show_review()
        dialog = workspace._dialog
        qtbot.addWidget(dialog)
        qtbot.waitExposed(dialog)
        if online:
            dialog.set_recipient("support")
        button = dialog.chat.draft_actions_button if online else dialog.local.draft_button
        menu = button.menu()
        actions = {action.objectName(): action for action in menu.actions()}
        assert {"feedbackSaveDraftAction", "feedbackClearDraftAction"} <= actions.keys()
        names = ("feedbackSaveDraftAction", "feedbackClearDraftAction")
        assert not {actions[name].text() for name in names} & {
            control.text() for control in dialog.findChildren(QPushButton)}
        for name in names:
            menu.popup(button.mapToGlobal(QPoint(0, button.height())))
            qtbot.waitUntil(menu.isVisible)
            qtbot.mouseClick(menu, Qt.MouseButton.LeftButton,
                            pos=menu.actionGeometry(actions[name]).center())
        assert saved == ["A suggestion"]
        assert workspace.draft.text == ""
        editor = dialog.chat.message_edit if online else dialog.editor
        assert editor.message_text() == ""
    finally:
        workspace.cleanup()
