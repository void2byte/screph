"""File-only experiment worker with an application-owned completion."""

from concurrent.futures import CancelledError
from dataclasses import dataclass
from threading import Event

from PySide6.QtCore import QRunnable

from ui_common.worker_result import WorkerResult

from ..adapters.experiment_read import (
    SequenceExperimentFileReadRequest,
    read_saved_experiment_file,
)
from ..contracts import SequenceExperimentReadPresentation


@dataclass(frozen=True, slots=True)
class ExperimentReadCompletion:
    request_id: str
    result: SequenceExperimentReadPresentation | None = None
    error: str = ""
    cancelled: bool = False


class ExperimentReadCancellation:
    """Destruction hook which retains events, never a widget or its owner."""

    def __init__(self):
        self.events: tuple[Event, ...] = ()

    def cancel(self, *_args):
        for event in self.events:
            event.set()


class ExperimentReadWorker(QRunnable):
    def __init__(self, request: SequenceExperimentFileReadRequest,
                 cancel_event: Event, deliver):
        super().__init__()
        self.request = request
        self.cancel_event = cancel_event
        # Survives deletion of the workspace, whose slot Qt then disconnects.
        self.result = WorkerResult(deliver)

    def run(self):
        try:
            if self.cancel_event.is_set():
                raise CancelledError()
            result = read_saved_experiment_file(self.request, self.cancel_event)
            completion = ExperimentReadCompletion(
                self.request.request_id, result=result,
                cancelled=self.cancel_event.is_set(),
            )
        except CancelledError:
            completion = ExperimentReadCompletion(self.request.request_id, cancelled=True)
        except Exception as exc:
            completion = ExperimentReadCompletion(
                self.request.request_id, error=str(exc),
                cancelled=self.cancel_event.is_set(),
            )
        self.result.deliver(completion)
