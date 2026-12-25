"""Support journeys must reach the support composer of the Agent-first editor."""

from types import SimpleNamespace

import pytest

from application_test_lab.feedback_demo.interaction import open_reference_menu
from application_test_lab.feedback_scenario import _reference_action
from application_test_lab.feedback_scope import FeedbackTestScope
from feedback.store import FeedbackStore
from gui.feedback.workspace import FeedbackWorkspace
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


@pytest.fixture
def scoped_dialog(qtbot, tmp_path, monkeypatch):
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "original.json"))
    scope = FeedbackTestScope(workspace, tmp_path / "isolated", "http://127.0.0.1:54321", "a" * 32)
    monkeypatch.setattr(scope.session.controller, "start_polling", lambda: None)
    try:
        workspace.draft.add_observations((Observation("one", TargetRef("ui", "main", "button"), "main",
            "2026-09-26T00:00:00Z", "Test button", Rect(0, 0, 10, 10), '{"kind":"button","enabled":true}'),))
        workspace.show_review()
        dialog = workspace._dialog
        assert dialog.chat is None  # The ordinary editor starts with the Agent recipient.
        scope.mark_dialog()
        dialog.resize(900, 600)
        qtbot.waitExposed(dialog)
        yield dialog
    finally:
        scope.close()
        workspace.cleanup()


def test_journey_opens_link_menu_in_support_composer(scoped_dialog):
    assert scoped_dialog.is_support_destination
    menu, action = _reference_action(scoped_dialog, "one", "feedbackExactContext")
    assert menu.isVisible() and action.isEnabled()
    menu.close()


def test_demo_opens_link_menu_in_support_composer(scoped_dialog):
    menu = open_reference_menu(SimpleNamespace(feedback_dialog=scoped_dialog),
                               scoped_dialog.chat.message_edit, "one")
    assert menu.isVisible()
    assert any(action.objectName() == "feedbackField_size" for action in menu.actions())
    menu.close()
