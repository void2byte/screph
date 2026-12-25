"""Camera-owned, process-contained public document execution."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from threading import Event

from PySide6.QtCore import QCoreApplication, QObject

from ai_agent.research import PublicResearchService, PublicHttpsResearchTransport, ResearchError
from camera_calibration.application.jobs import CalibrationJobs


def execute_public_research(kind, payload):
    """Fixed child operation; no model, credential, browser or arbitrary URL bypass."""
    if set(payload) != {"argument", "search_provider"} or kind not in {"research_search", "research_read"}:
        raise ResearchError("research.invalid_request")
    app = QCoreApplication.instance() or QCoreApplication([])
    transport = PublicHttpsResearchTransport(search_provider=payload["search_provider"])
    operation = "search" if kind == "research_search" else "read"
    return getattr(transport, operation)(payload["argument"], Event())


class _ResearchWorkspaceRetirement(QObject):
    """Retire disk transport only after the process owner confirms drainage."""
    def __init__(self, owner, jobs, path):
        super().__init__(QCoreApplication.instance())
        self.jobs, self.path = jobs, Path(path).resolve(strict=True)
        owner.destroyed.connect(self.retire)
        jobs.destroyed.connect(self.cleanup)

    def retire(self, *_):
        self.jobs.close()

    def cleanup(self, *_):
        # CalibrationJobs deletes itself only after containment/native thread
        # drainage. Cleanup failure retains that owner and therefore this path.
        if self.path.parent == Path(tempfile.gettempdir()).resolve() and self.path.name.startswith("screph-camera-research-"):
            shutil.rmtree(self.path)
        self.deleteLater()


class CameraPublicResearchService(PublicResearchService):
    """Production uses the existing worker host; injected test transports stay local."""
    def __init__(self, *, revision_provider, transport=None, parent=None):
        self._process_jobs = None
        self._process_job_id = ""
        self._research_job_id = ""
        super().__init__(revision_provider=revision_provider, transport=transport, parent=parent)
        if transport is None:
            self._workspace = Path(tempfile.mkdtemp(prefix="screph-camera-research-"))
            self._process_jobs = CalibrationJobs(self)
            self._retirement = _ResearchWorkspaceRetirement(self, self._process_jobs, self._workspace)
            self._process_jobs.completed.connect(self._process_completed)
            self._process_jobs.failed.connect(self._process_failed)
            self._process_jobs.cancelled.connect(self._process_cancelled)
            self._process_jobs.cleanup_blocked.connect(self._process_cleanup_blocked)

    def _schedule(self, operation, argument, job_id, cancelled):
        if self._process_jobs is None:
            return super()._schedule(operation, argument, job_id, cancelled)
        try:
            self._research_job_id = job_id
            self._process_job_id = self._process_jobs.start("research_" + operation,
                {"argument": argument, "search_provider": self.transport.search_provider}, self._workspace)
        except (ValueError, RuntimeError):
            self._completed(job_id, {}, "research.worker_unavailable")

    @property
    def is_busy(self):
        return super().is_busy or bool(self._process_jobs and self._process_jobs.is_running)

    def start(self, operation, argument):
        if self.is_busy:
            raise ResearchError("research.busy")
        return super().start(operation, argument)

    def cancel(self, job_id=None):
        super().cancel(job_id)
        if self._process_jobs is not None and (job_id is None or job_id == self._research_job_id):
            self._process_jobs.cancel()

    def cancel_stale_context(self):
        current = self.revision_provider()
        for job_id, row in tuple(self._jobs.items()):
            if row["state"] == "pending" and row["revision"] != current:
                self.cancel(job_id)

    def status(self, job_id):
        status = super().status(job_id)
        if status["state"] == "stale" and self._jobs[job_id]["state"] == "pending":
            self.cancel(job_id)
        return status

    def _process_completed(self, job_id, output):
        if job_id == self._process_job_id:
            self._completed(self._research_job_id, output, "")
            self.changed.emit()

    def _process_failed(self, job_id, error):
        if job_id == self._process_job_id:
            code = "research.worker_timeout" if "time limit" in error else "research.worker_failed"
            self._completed(self._research_job_id, {}, code)
            self.changed.emit()

    def _process_cancelled(self, job_id):
        if job_id == self._process_job_id:
            self._completed(self._research_job_id, {}, "research.cancelled")
            self.changed.emit()

    def _process_cleanup_blocked(self, job_id, error):
        if job_id == self._process_job_id:
            row = self._jobs[self._research_job_id]
            row["state"], row["error_code"] = "failed", "research.cleanup_blocked"
            self.changed.emit()
