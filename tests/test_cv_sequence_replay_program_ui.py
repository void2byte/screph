"""User-triggered replay program presentation through the public Sequence port."""
import pytest
from PySide6.QtCore import QCoreApplication, QTranslator

from tests.test_ai_agent_cv_sequence import _owners


def test_replay_button_requires_explicit_click_and_current_identity(qtbot):
    _panel, workspace, _video, _source = _owners(qtbot)
    button = workspace.open_replay_program_button
    assert button.objectName() == "sequence_open_replay_program"
    assert not button.isEnabled()
    calls = []
    workspace.present_replay_program_action(lambda: calls.append("opened"), lambda: True)
    assert button.isEnabled()
    assert calls == []
    button.click()
    assert calls == ["opened"]
    workspace.clear_replay_program_action()
    assert not button.isEnabled()
    button.click()
    assert calls == ["opened"]


@pytest.mark.parametrize("failure", ["stale", "guard-error", "open-error"])
def test_replay_stale_or_failed_owner_does_not_escape_qt(qtbot, caplog, failure):
    _panel, workspace, _video, _source = _owners(qtbot)
    calls = []

    def current():
        if failure == "guard-error":
            raise RuntimeError("owner unavailable")
        return failure != "stale"

    def open_program():
        if failure == "open-error":
            raise RuntimeError("working copy conflict")
        calls.append("opened")

    workspace.present_replay_program_action(open_program, current)
    workspace.open_replay_program_button.click()
    assert calls == []
    assert not workspace.open_replay_program_button.isEnabled()
    assert "Не удалось открыть" in workspace.status_label.text()
    assert "Sequence replay program opening rejected" in caplog.text


def test_replaced_action_and_invalidated_context_cannot_open_old_program(qtbot):
    _panel, workspace, _video, _source = _owners(qtbot)
    calls = []

    def replace_action():
        workspace.present_replay_program_action(lambda: calls.append("new"), lambda: True)
        return True

    workspace.present_replay_program_action(lambda: calls.append("old"), replace_action)
    workspace.open_replay_program_button.click()
    assert calls == []
    assert workspace.open_replay_program_button.isEnabled()
    workspace.open_replay_program_button.click()
    assert calls == ["new"]
    workspace.invalidate_host_context()
    assert not workspace.open_replay_program_button.isEnabled()


class _ReplayTranslator(QTranslator):
    def isEmpty(self):
        return False

    def translate(self, context, source, disambiguation=None, n=-1):
        if source == "Открыть программу в Screph Code":
            return "Open replay program in Screph Code"
        return ""


def test_retranslation_preserves_ready_action_without_opening(qtbot):
    _panel, workspace, _video, _source = _owners(qtbot)
    calls = []
    workspace.present_replay_program_action(lambda: calls.append("opened"), lambda: True)
    translator = _ReplayTranslator()
    assert QCoreApplication.installTranslator(translator)
    try:
        workspace.retranslate_ui()
        button = workspace.open_replay_program_button
        assert button.text() == "Open replay program in Screph Code"
        assert button.accessibleName() == button.text()
        assert button.isEnabled()
        assert calls == []
    finally:
        QCoreApplication.removeTranslator(translator)
