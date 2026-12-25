"""Cooperative proof of a Workbench's asynchronous controller shutdown."""
from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QTimer
from shiboken6 import isValid


class RuntimeWindowCleanup:
    def __init__(self, window, *, timeout_seconds=35):
        self.window = window
        self.owner = window._close_owner
        self.timeout_seconds = timeout_seconds
        self.deadline = None
        self.complete = False
        self.error = None

    def request(self):
        if self.deadline is not None:
            return
        self.deadline = monotonic() + self.timeout_seconds
        try:
            if isValid(self.window):
                # The first close event deliberately ignores the event while
                # the production owner drains its controller off the GUI thread.
                self.window.close()
            else:
                self.owner.request_close(full=True)
        except Exception as exc:
            self.error = exc

    def settled(self):
        self.request()
        if self.complete or self.error is not None:
            return True
        status = self.owner.advance()
        if status.error is not None:
            self.error = status.error
        elif self.owner.cleanup_complete is True:
            if isValid(self.window) and not self.window.close():
                self.error = RuntimeError("Run and inspect refused close after controller cleanup")
            else:
                self.complete = True
        elif monotonic() >= self.deadline:
            self.error = TimeoutError("Run and inspect cleanup did not finish within "
                                      f"{self.timeout_seconds:g} seconds")
        return self.complete or self.error is not None

    def require_complete(self):
        if not self.settled():
            raise RuntimeError("Run and inspect cleanup is still pending")
        if self.error is not None:
            raise self.error

    def evidence(self):
        return {"cleanup_complete": self.complete,
                "worker_busy": self.owner.status.busy,
                "error": "" if self.error is None else f"{type(self.error).__name__}: {self.error}"}


def register_runtime_cleanup(execution, session):
    sessions = getattr(execution, "_runtime_cleanup_sessions", None)
    if sessions is None:
        sessions = execution._runtime_cleanup_sessions = []
    sessions.append(session)


def runtime_cleanup_result(execution, error, detail, *, blocked=False):
    """Delay the final result, leaving the GUI event loop and owner alive."""
    sessions = getattr(execution, "_runtime_cleanup_sessions", ())
    if not sessions:
        return error, detail, blocked
    execution.timer.stop()
    previous = getattr(execution, "_runtime_finish_outcome", None)
    if previous is None or (error and not previous[0]):
        execution._runtime_finish_outcome = error, detail, blocked
    settled = [session.cleanup_ready() for session in sessions]
    if all(settled):
        execution.final_evidence["runtime_cleanup"] = [session.cleanup_evidence() for session in sessions]
        return execution._runtime_finish_outcome
    if not getattr(execution, "_runtime_finish_scheduled", False):
        execution._runtime_finish_scheduled = True

        def resume():
            execution._runtime_finish_scheduled = False
            if not execution.done:
                next_error, next_detail, next_blocked = execution._runtime_finish_outcome
                execution._finish(next_error, next_detail, blocked=next_blocked)

        QTimer.singleShot(25, resume)
    return None
