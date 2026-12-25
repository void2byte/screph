"""Stage a reviewed draft as a new task of Screph Code."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from feedback.agent_context import FrozenTaskContext
from ui_common.support_message_edit import reviewed_limit_text
from .media_io import MediaIO


class AgentTaskHandoff(QObject):
    busy_changed = Signal(bool)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self.io = MediaIO(self)
        self.io.finished.connect(self._finished)
        self._generation = 0
        self._pending = None

    @property
    def busy(self):
        return self.io.busy

    def stage(self):
        workspace = self.workspace
        if workspace._closed or self.busy or workspace.support_is_sending():
            return False
        if too_much := reviewed_limit_text(workspace.draft, for_task=True):
            workspace.status_changed.emit(too_much)
            return False
        try:
            frozen = FrozenTaskContext.from_draft(workspace.draft)
        except (TypeError, ValueError):
            workspace.status_changed.emit(self.tr("Добавьте описание задачи и проверьте ссылки на выбранные объекты и снимки."))
            return False
        self._generation += 1
        self._pending = (self._generation, workspace.draft.draft_id, workspace.draft.revision)
        self.io.submit(self._generation, frozen.publish_for_task)
        self.busy_changed.emit(True)
        workspace.status_changed.emit(self.tr("Подготавливаю выбранный контекст для задачи Агента…"))
        return True

    def cancel(self):
        # A started write can finish locally, but loses permission to open a task.
        self._generation += 1
        self._pending = None

    def _finished(self, generation, prepared):
        self.busy_changed.emit(False)
        pending, self._pending = self._pending, None
        workspace = self.workspace
        if workspace._closed or pending is None:
            return
        if pending != (generation, workspace.draft.draft_id, workspace.draft.revision):
            workspace.status_changed.emit(self.tr("Черновик изменился. Проверьте его и повторите передачу Агенту."))
            return
        if prepared is None:
            workspace.status_changed.emit(self.tr("Не удалось сохранить проверенный контекст. Черновик сохранён; повторите передачу."))
            return
        try:
            from ide_interaction.codegen.workspace_entry import open_codegen_context_task

            opened = open_codegen_context_task(prepared=prepared, settings_manager=workspace.settings_manager)
            if not opened.get("opened") or opened.get("task_submitted") is not False:
                raise ValueError("context_task_not_staged")
        except Exception:
            # Do not leak paths, approved contents or credentials into status/logs.
            workspace.status_changed.emit(self.tr("Не удалось открыть задачу Агента. Контекст сохранён локально, черновик остался на месте."))
            return
        workspace.status_changed.emit(self.tr("Открыта новая задача Агента. Проверьте сообщение и отправьте его в задаче."))

    def cleanup(self):
        self.cancel()
        self.io.close()
