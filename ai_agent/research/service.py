"""Bounded async research jobs, correlated to one revocable owner context."""
from __future__ import annotations

from copy import deepcopy
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ui_common.worker_result import WorkerResult

from .transport import PublicHttpsResearchTransport, ResearchError


class _Worker(QRunnable):
    def __init__(self, operation, argument, job_id, cancelled, transport, deliver):
        super().__init__()
        self.operation, self.argument, self.job_id = operation, argument, job_id
        self.cancelled, self.transport = cancelled, transport
        # The application owns the result: a worker can finish after the GUI
        # service is deleted, and Qt then has no receiver to call.
        self.result = WorkerResult(deliver)

    def run(self):
        result, error = {}, ""
        try:
            result = getattr(self.transport, self.operation)(self.argument, self.cancelled)
        except Exception as exc:
            # Exceptions from network libraries can contain URLs/local paths.
            error = str(exc) if isinstance(exc, ResearchError) else "research.transport_failed"
        self.result.deliver(self.job_id, result, error)


class PublicResearchService(QObject):
    changed = Signal()

    def __init__(self, *, revision_provider, transport=None, parent=None):
        super().__init__(parent)
        self.revision_provider = revision_provider
        self.transport = transport or PublicHttpsResearchTransport()
        self._jobs, self._documents = {}, {}
        jobs = self._jobs
        transport_owner = self.transport
        def dispose_jobs():
            for row in jobs.values():
                row["cancelled"].set()
                cancel = getattr(transport_owner, "cancel", None)
                if callable(cancel):
                    cancel(row["cancelled"])
        self.destroyed.connect(dispose_jobs)

    def start(self, operation, argument):
        if operation not in {"search", "read"}:
            raise ResearchError("research.operation_unavailable")
        if sum(row["state"] == "pending" for row in self._jobs.values()) >= 1:
            raise ResearchError("research.busy")
        if len(self._jobs) >= 24:
            raise ResearchError("research.session_limit")
        if operation == "read":
            if argument not in self._documents:
                raise ResearchError("research.document_not_selected")
            if self._documents[argument]["revision"] != self.revision_provider():
                raise ResearchError("research.document_context_stale")
            argument = self._documents[argument]["url"]
        job_id, cancelled = uuid4().hex, Event()
        self._jobs[job_id] = {"state": "pending", "cancelled": cancelled, "revision": self.revision_provider(),
                              "operation": operation, "output": {}, "error_code": ""}
        self._schedule(operation, argument, job_id, cancelled)
        return {"state": "pending", "job_id": job_id, "terminal": False}

    def _schedule(self, operation, argument, job_id, cancelled):
        QThreadPool.globalInstance().start(_Worker(operation, argument, job_id, cancelled, self.transport, self._delivered))

    @Slot(object)
    def _delivered(self, values):
        self._completed(*values)

    def _completed(self, job_id, output, error):
        row = self._jobs.get(job_id)
        if row is None or row["state"] != "pending":
            return
        try:
            current = self.revision_provider()
        except (ValueError, RuntimeError):
            current = None
        if row["cancelled"].is_set():
            row["state"] = "cancelled"
        elif row["revision"] != current:
            row["state"], row["error_code"] = "stale", "research.context_stale"
        elif error:
            row["state"], row["error_code"] = "failed", error
        else:
            row["state"] = "completed"
            output = deepcopy(dict(output))
            for document in output.get("results", []):
                ref = uuid4().hex
                document["document_ref"] = ref
                self._documents[ref] = {**deepcopy(document), "revision": row["revision"]}
            row["output"] = output
        self.changed.emit()

    def status(self, job_id):
        if job_id not in self._jobs:
            raise ResearchError("research.job_not_owned")
        row = self._jobs[job_id]
        if row["revision"] != self.revision_provider():
            return {"job_id": job_id, "state": "stale", "terminal": True, "error_code": "research.context_stale"}
        return {"job_id": job_id, "state": row["state"], "terminal": row["state"] != "pending",
                "error_code": row["error_code"], "output": deepcopy(row["output"])}

    def owns(self, job_id):
        return job_id in self._jobs

    @property
    def is_busy(self):
        return any(row["state"] == "pending" for row in self._jobs.values())

    def cancel(self, job_id=None):
        for key, row in self._jobs.items():
            if (job_id is None or key == job_id) and row["state"] == "pending":
                row["cancelled"].set(); row["state"] = "cancelled"
                cancel = getattr(self.transport, "cancel", None)
                if callable(cancel):
                    cancel(row["cancelled"])
        self.changed.emit()
