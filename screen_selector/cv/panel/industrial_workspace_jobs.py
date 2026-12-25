from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from screen_selector.cv.industrial.domain.diagnostics import IndustrialDiagnostic
from screen_selector.cv.industrial.store_contracts import IndustrialCvPersistenceError


@dataclass(frozen=True)
class _IndustrialWorkspaceFailure:
    error_kind: str
    message: str
    diagnostic: dict[str, Any] | None = None


class IndustrialWorkspaceJobController(QObject):
    """Mode adapter over the shared typed Qt background-job contract."""

    started = Signal(str)
    succeeded = Signal(str, object)
    failed = Signal(str, object)
    idle = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs = QtJobController(self)
        self._jobs.started.connect(lambda request: self.started.emit(request.operation))
        self._jobs.finished.connect(self._on_finished)
        self._jobs.idle.connect(lambda request: self.idle.emit(request.operation))

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running

    @property
    def operation(self) -> str:
        request = self._jobs.active_request
        return request.operation if request is not None else ""

    def start(
        self,
        operation: str,
        execute: Callable[[], Any],
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        if not callable(execute):
            raise TypeError("Industrial workspace execution port must be callable.")

        def run(_request, token):
            token.checkpoint()
            try:
                result = execute()
            except IndustrialCvPersistenceError as exc:
                result = _IndustrialWorkspaceFailure(
                    error_kind="persistence",
                    message=str(exc),
                    diagnostic=exc.diagnostic.to_dict(),
                )
            token.checkpoint()
            return result

        self._jobs.start(
            operation,
            run,
            timeout_seconds=timeout_seconds,
        )

    def cancel(self, reason: str = "Industrial workspace job was cancelled.") -> bool:
        return self._jobs.cancel(reason)

    @Slot()
    def shutdown(self) -> None:
        self._jobs.shutdown()

    @Slot(object)
    def _on_finished(self, result: JobResult) -> None:
        operation = result.request.operation
        if result.status == JobStatus.SUCCEEDED:
            if isinstance(result.value, _IndustrialWorkspaceFailure):
                failure = result.value
                if failure.error_kind == "persistence" and failure.diagnostic is not None:
                    self.failed.emit(
                        operation,
                        IndustrialCvPersistenceError(
                            IndustrialDiagnostic.from_dict(failure.diagnostic)
                        ),
                    )
                    return
                self.failed.emit(operation, RuntimeError(failure.message))
                return
            self.succeeded.emit(operation, result.value)
            return
        message = (
            result.error.message if result.error is not None else result.status.value
        )
        self.failed.emit(operation, RuntimeError(message))
