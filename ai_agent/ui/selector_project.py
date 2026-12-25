"""Dialogues follow the project of the Selector window."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Slot

from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.service import ConversationProject, conversation_service
from ai_agent.ui.selector_integration import build_selector_context


class SelectorProjectFollower(QObject):
    """Lives with its window. On a save an open dialogue is moved at once, the others in a worker."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        window.project_undo_service.history_replaced.connect(self._opened)
        window.project_path_changed.connect(self._saved)
        self._opened()

    def _project(self, path: str) -> ConversationProject:
        return ConversationProject.opened(path, self._window.project_undo_service.project_generation)

    @Slot()
    def _opened(self) -> None:
        conversation_service().project = self._project(self._window.canvas_controller.current_project_file_path or "")
        chat = getattr(self._window, "ai_agent_workspace", None)
        if chat is not None:  # the panel may have made it before the project was there
            chat.open_context(build_selector_context(self._window))
            chat.conversations.return_to_connected()

    @Slot(str, str, bool)
    def _saved(self, former: str, current: str, same_project: bool) -> None:
        service, previous = conversation_service(), self._project(former)
        conversation_coordinator().project_saved(previous, current, whole=same_project)
        service.post(service.project_saved, previous, current, whole=same_project)
