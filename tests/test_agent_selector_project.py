"""Dialogues with connected agents stay with the project of the Selector window."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from ai_agent.conversations import service as conversations
from ai_agent.ui import selector_project
from ai_agent.ui.selector_project import SelectorProjectFollower
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService


class _Selector(QObject):
    project_path_changed = Signal(str, str, bool)

    def __init__(self):
        super().__init__()
        self.canvas_controller = SimpleNamespace(current_project_file_path=None)
        self.project_undo_service = ProjectUndoService(project_generation=0, initially_clean=True, parent=self)


def test_a_dialogue_follows_the_first_save_and_not_the_next_project(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(conversations, "default_sessions_root", lambda: tmp_path)
    service, window = conversations.conversation_service(), _Selector()
    begun_before_the_window = service.create(session="a" * 32, agent="claude-code")
    SelectorProjectFollower(window)
    assert [row["conversation_id"] for row in service.conversations()] == [begun_before_the_window]

    path = str(tmp_path / "menu.json")
    window.canvas_controller.current_project_file_path = path
    window.project_path_changed.emit("", path, True)
    service.post(lambda: None).result(10)
    assert service.project.path == path
    assert [row["conversation_id"] for row in service.conversations()] == [begun_before_the_window]

    window.canvas_controller.current_project_file_path, seen = None, []
    monkeypatch.setattr(selector_project, "build_selector_context", lambda _window: service.project)
    returned = []
    window.ai_agent_workspace = SimpleNamespace(
        open_context=seen.append,
        conversations=SimpleNamespace(return_to_connected=lambda: returned.append(service.project)))
    window.project_undo_service.reset_for_document(1, initially_clean=True)
    assert seen == returned == [service.project]
    assert service.project == conversations.ConversationProject.opened("", 1)
    assert service.conversations() == []
