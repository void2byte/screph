"""Execution lifecycle shared by all live scenarios."""

from __future__ import annotations

from collections.abc import Callable
import traceback
from typing import Any
from PySide6.QtCore import QObject, QTimer, Signal
from .performance import PerformanceRecorder


class ScenarioExecution(QObject):
    presentation_event = Signal(object)
    finishing = Signal()
    progress = Signal(int, str)
    completed = Signal(object)
    failed = Signal(str, str)
    blocked = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.performance = PerformanceRecorder()

    def start(self) -> None:
        raise NotImplementedError

    def cancel(self) -> None:
        self.failed.emit("Scenario cancelled", "")

    def suspend_for_model_review(self) -> None:
        """Cooperative scenarios override this to freeze their local waits."""

    def resume_from_model_review(self) -> None:
        """Resume only after the operator has resolved the model limit."""



class ImmediateExecution(ScenarioExecution):
    def __init__(self, callback: Callable[[], dict[str, Any]], parent=None) -> None:
        super().__init__(parent)
        self._callback = callback
        self._cancelled = False
        self._executing = False

    def start(self) -> None:
        QTimer.singleShot(0, self._execute)

    def _execute(self) -> None:
        if self._cancelled:
            return
        self._executing = True
        try:
            result = self._callback()
        except Exception as error:
            self.failed.emit(str(error), traceback.format_exc())
        else:
            if self._cancelled:
                self.failed.emit("Scenario cancelled", "")
            else:
                self.completed.emit(result)
        finally:
            self._executing = False

    def cancel(self) -> None:
        self._cancelled = True
        if not self._executing:
            super().cancel()

