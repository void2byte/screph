"""Application-owned projection of one retained runtime mutation operation."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, Slot
from PySide6.QtWidgets import QApplication

from runtime.qt_jobs import QtJobController


@dataclass
class _ReadinessObservation:
    """Plain worker report retained even when Qt delivery is cancelled."""
    status: str = "pending"


class RuntimeDependencyJobs(QObject):
    """QtJob owns execution/drain; the operation owns all native resources.

    Only the latest exact job ID is addressable. Replacing a completed projection
    does not make its ID an alias for a later repair/removal.
    """

    def __init__(self):
        app = QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("Runtime dependency jobs require the application GUI thread")
        super().__init__(app)
        self.controller = QtJobController(self)
        self.controller.finished.connect(self._finished)
        self.request = None
        self.operation = None
        self.action = ""
        self.component_id = ""
        self._observation = _ReadinessObservation()
        self._job_error_code = None

    @property
    def busy(self):
        return self.controller.is_running or (
            self.operation is not None and self.operation.cleanup_complete is not True
        )

    def start(self, operation, *, action, component_id, service):
        if self.busy:
            raise RuntimeError("Runtime dependency operation is still active")
        observation = _ReadinessObservation()

        def execute(_request, _token):
            outcome = operation.run(wait_for_cleanup=True)
            refresh_status = "not_needed"
            if (outcome.cleanup_complete is True and outcome.result is not None
                    and outcome.result.code != "install_destination_busy"):
                try:
                    if outcome.result.refreshed_snapshot is not None:
                        service.state_store.save(outcome.result.refreshed_snapshot)
                    else:
                        service.refresh_status()
                except Exception:
                    # The mutation receipt remains authoritative even if its
                    # subsequent readiness observation cannot be published.
                    refresh_status = "failed"
                else:
                    refresh_status = "succeeded"
            observation.status = refresh_status
            return {"refresh_status": refresh_status}

        try:
            request = self.controller.start(
                f"runtime_dependency_{action}", execute, resource=operation,
            )
        except Exception:
            # QThread.start can raise after taking ownership. Keep the same job
            # addressable for status/stop/retry instead of dropping its resource.
            request = self.controller.active_request
            if request is None:
                raise
        self.operation = operation
        self.action = action
        self.component_id = component_id
        self._observation = observation
        self._job_error_code = None
        self.request = request
        return {**self.snapshot(request.job_id), "state": "running"}

    def _require_current(self, job_id):
        if self.request is None or job_id != self.request.job_id:
            raise KeyError(job_id)

    def snapshot(self, job_id):
        self._require_current(job_id)
        operation = self.operation
        cleanup_complete = operation.cleanup_complete is True
        pending_code = operation.cleanup_error_code
        payload = {
            "job_id": job_id, "action": self.action,
            "request_accepted": True,
            "component_id": self.component_id,
            "state": "cleanup_pending" if not cleanup_complete and pending_code else "running",
            "cleanup_complete": cleanup_complete,
            "cleanup_error_code": pending_code,
            "refresh_status": self._observation.status,
        }
        if self.controller.is_running or not cleanup_complete:
            return payload
        receipt = operation.outcome().result
        if receipt is None:
            payload.update(state="failed", error_code=self._job_error_code or "runtime_dependency_receipt_missing")
            return payload
        payload["state"] = (
            "succeeded" if receipt.ok else
            "cancelled" if receipt.code == "install_cancelled" else "failed"
        )
        payload["install_result" if self.action == "repair" else "remove_result"] = receipt.to_dict()
        if self._observation.status == "failed":
            payload["refresh_error_code"] = "runtime_dependency_refresh_failed"
        return payload

    def cancel(self, job_id):
        self._require_current(job_id)
        accepted = self.controller.cancel("Runtime dependency cancellation requested.")
        return {**self.snapshot(job_id), "cancel_requested": accepted}

    def retry_cleanup(self, job_id):
        self._require_current(job_id)
        accepted = False
        if self.operation.cleanup_complete is not True and self.operation.cleanup_error_code:
            accepted = self.controller.retry_cleanup()
        return {**self.snapshot(job_id), "cleanup_retry_requested": accepted}

    @Slot(object)
    def _finished(self, result):
        if self.request is None or result.request.job_id != self.request.job_id:
            return
        if result.error is not None:
            self._job_error_code = result.error.code.value
