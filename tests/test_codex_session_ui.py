from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from ide_interaction.codex_session_ui import CodexSessionDialog
from tests.agents_stop_test_support import stop  # noqa: F401
from ui_common.agent_dialogs import DialogAccessError, install_agent_dialogs


def test_destroying_the_session_view_stops_its_worker(qtbot, monkeypatch):
    from i18n import translation_manager
    monkeypatch.setattr(translation_manager, "get_translation_manager", lambda _: SimpleNamespace(register_widget=lambda _: None))
    stopped = []
    session = SimpleNamespace(settings=None, done=False, stop=lambda: stopped.append(True),
        answer_approval=lambda _, **kwargs: None, snapshot=lambda: {
            "usage": None, "model": "gpt-5.6-terra", "status": "running", "result": "", "message": "", "approval": None})
    parent = QWidget()
    dialog = CodexSessionDialog(session, parent)
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    parent.deleteLater()
    qtbot.waitUntil(lambda: bool(stopped))


def test_a_draft_starts_only_while_the_agents_may_work(qtbot, monkeypatch, stop):  # noqa: F811
    from i18n import translation_manager
    monkeypatch.setattr(translation_manager, "get_translation_manager", lambda _: SimpleNamespace(register_widget=lambda _: None))
    session = SimpleNamespace(settings=None, done=False, stop=lambda: None, snapshot=lambda: {
        "usage": None, "model": "fixture", "status": "draft", "result": "", "message": "", "approval": None})
    dialog = CodexSessionDialog(session)
    qtbot.addWidget(dialog)
    row = dialog.findChild(QWidget, "agentsStoppedRow")
    assert dialog.start_button.isEnabled() and row.isHidden()
    dialog.findChild(QWidget, "stopAllAgentsButton").click()
    qtbot.waitUntil(lambda: not row.isHidden() and not dialog.start_button.isEnabled())
    stop.release()
    qtbot.waitUntil(lambda: row.isHidden() and dialog.start_button.isEnabled())


def test_dialog_answers_the_displayed_proposal_and_disables_repeated_click(qtbot, qapp, monkeypatch):
    from i18n import translation_manager
    monkeypatch.setattr(translation_manager, "get_translation_manager", lambda _: SimpleNamespace(register_widget=lambda _: None))
    answers = []
    shown = {"request_id": "first", "thread_id": "thread", "turn_id": "turn", "command": "echo first"}
    state = {"usage": None, "model": "fixture", "status": "waiting_approval", "result": "",
             "message": "", "approval": shown}
    session = SimpleNamespace(settings=None, done=False, stop=lambda: None,
        answer_approval=lambda approved, **identity: answers.append((approved, identity)), snapshot=lambda: dict(state))
    dialog = CodexSessionDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.timer.stop()
    registry = install_agent_dialogs(qapp)
    row = next(row for row in registry.list_dialogs()["dialogs"] if row["object_name"] == "codexSessionDialog")
    for button in (dialog.accept, dialog.decline):  # Another agent never permits this agent's action.
        with pytest.raises(DialogAccessError, match="dialogs.human_only"):
            registry.respond(row["dialog_id"], row["revision"], registry._control_id(button))
    # The native owner received another request before the next GUI refresh.
    state["approval"] = {**shown, "request_id": "second", "command": "echo second"}
    qtbot.mouseClick(dialog.accept, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.accept, Qt.MouseButton.LeftButton)
    assert answers == [(True, {"request_id": "first", "thread_id": "thread", "turn_id": "turn"})]
    assert not dialog.accept.isEnabled() and not dialog.decline.isEnabled()
    dialog.refresh()
    qtbot.mouseClick(dialog.decline, Qt.MouseButton.LeftButton)
    assert answers[-1] == (False, {"request_id": "second", "thread_id": "thread", "turn_id": "turn"})
