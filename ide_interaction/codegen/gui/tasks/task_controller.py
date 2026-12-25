from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from .task_manager import TaskManager
from .ui_state import TaskUIState


@dataclass(frozen=True)
class TaskControllerCallbacks:
    set_progress_visible: Callable[[bool], None]
    set_progress_value: Callable[[int], None]
    update_buttons: Callable[[], None]


class TaskController:
    def __init__(
        self,
        *,
        tasks: TaskManager,
        ui: TaskUIState,
        callbacks: TaskControllerCallbacks,
    ) -> None:
        self._tasks = tasks
        self._ui = ui
        self._cb = callbacks

    def begin(
        self,
        name: str,
        worker: object,
        *,
        show_progress: bool = True,
        reset_progress: Optional[int] = 0,
    ) -> None:
        self._ui.set_busy(True)
        if show_progress:
            self._cb.set_progress_visible(True)
        if reset_progress is not None:
            self._cb.set_progress_value(int(reset_progress))
        self._tasks.set_worker(name, worker)

    def end(self, name: str, *, hide_progress: bool = True) -> None:
        self._tasks.clear_worker(name)
        if hide_progress:
            self._cb.set_progress_visible(False)
        self._ui.set_busy(False)
        self._cb.update_buttons()

    def stop_all(self, *, wait_ms: int = 80, hide_progress: bool = True) -> None:
        self._tasks.stop_all(wait_ms=wait_ms)
        still_running = self._tasks.any_running()
        if hide_progress and not still_running:
            self._cb.set_progress_visible(False)
        self._ui.set_busy(still_running)
        self._cb.update_buttons()
