"""Qt lifetime owner for separate, asynchronous Capture window sessions.

The registry holds resources after their widget goes away. A session leaves
only when native cleanup and worker exit have both been confirmed. Runtime
programs own their sessions separately from their temporary startup picker.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
import weakref

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot
from shiboken6 import isValid

from utils.qt_threading import require_qt_gui_thread
from ui_common.application_shutdown import application_shutdown_barrier

if TYPE_CHECKING:
    from screph_capture.window_capture_session import WindowCaptureSession


@dataclass
class _RetainedSession:
    owner: weakref.ReferenceType
    connection: object
    closing: bool = False
    close_error: str = ""
    reported_error: str = ""


class WindowCaptureRegistry(QObject):
    """One QApplication registry; each Capture controller keeps its own session."""

    state_changed = Signal()
    cleanup_blocked = Signal(object)
    settled = Signal()

    def __init__(self, app: QCoreApplication, *, shutdown_barrier=None):
        self._require_gui_thread()
        super().__init__(app)
        self._sessions: dict[WindowCaptureSession, _RetainedSession] = {}
        self._quitting = False
        self._shutdown_barrier = shutdown_barrier or application_shutdown_barrier()
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll_cleanup)
        app.aboutToQuit.connect(self._emergency_stop)

    @staticmethod
    def _require_gui_thread() -> None:
        if not require_qt_gui_thread("Capture window session ownership"):
            raise RuntimeError("window_registry_gui_thread_required")

    @property
    def quitting(self) -> bool:
        return self._quitting

    def retain(self, session: WindowCaptureSession, *, owner: QObject) -> None:
        self._require_gui_thread()
        if self._quitting:
            raise RuntimeError("window_registry_quitting")
        if not isinstance(owner, QObject) or not isValid(owner):
            raise ValueError("window_session_owner_unavailable")
        if owner.thread() is not self.thread():
            raise ValueError("window_session_owner_thread_invalid")
        existing = self._sessions.get(session)
        if existing is not None:
            if existing.owner() is not owner or existing.closing:
                raise ValueError("window_session_already_owned")
            return
        self._shutdown_barrier.retain(
            self, request_stop=self._begin_shutdown, is_stopped=lambda: not self._sessions)
        registry_ref = weakref.ref(self)

        def owner_destroyed(*_args):
            registry = registry_ref()
            if registry is not None and isValid(registry):
                registry.release(session)
            else:
                # This path is only emergency QObject teardown after the event
                # loop; the session itself has no Qt/UI dependency.
                session.request_close()

        connection = owner.destroyed.connect(owner_destroyed)
        self._sessions[session] = _RetainedSession(weakref.ref(owner), connection)
        self.state_changed.emit()

    def release(self, session: WindowCaptureSession) -> None:
        """Request cleanup; never wait for a native call from the GUI thread."""
        self._require_gui_thread()
        retained = self._sessions.get(session)
        if retained is None or retained.closing:
            return
        retained.closing = True
        try:
            session.request_close()
        except Exception:
            retained.close_error = "window_close_request_failed"
        self._timer.start()
        self.state_changed.emit()

    def retry_cleanup(self, session: WindowCaptureSession, *, timeout: float = 2.5) -> bool:
        """An explicit retry; the session prevents competing cleanup workers."""
        self._require_gui_thread()
        retained = self._sessions.get(session)
        if retained is None or not retained.closing:
            return False
        try:
            accepted = session.retry_cleanup(timeout=timeout) is True
        except Exception:
            retained.close_error = "window_cleanup_retry_failed"
            accepted = False
        if accepted:
            retained.close_error = retained.reported_error = ""
        self._timer.start()
        return accepted

    def snapshot(self) -> dict:
        self._require_gui_thread()
        rows = []
        for session, retained in self._sessions.items():
            try:
                status = session.snapshot()
                rows.append({"closing": retained.closing, **status,
                             "registry_error": retained.close_error})
            except Exception:
                rows.append({"closing": retained.closing, "thread_alive": None,
                             "cleanup_complete": False,
                             "registry_error": "window_session_snapshot_failed"})
        return {"quitting": self._quitting, "session_count": len(rows), "sessions": rows}

    @Slot()
    def _begin_shutdown(self) -> None:
        self._quitting = True
        for session in tuple(self._sessions):
            self.release(session)

    @Slot()
    def _poll_cleanup(self) -> None:
        changed = False
        for session, retained in tuple(self._sessions.items()):
            if not retained.closing:
                continue
            error = retained.close_error
            try:
                state = session.snapshot()
                if state.get("cleanup_complete") is True and state.get("thread_alive") is False:
                    QObject.disconnect(retained.connection)
                    del self._sessions[session]
                    changed = True
                    continue
                if state.get("thread_alive") is False:
                    error = error or state.get("cleanup_error_code") or "window_cleanup_incomplete"
            except Exception:
                error = error or "window_session_snapshot_failed"
            if error and error != retained.reported_error:
                retained.reported_error = error
                self.cleanup_blocked.emit({"session": session, "error_code": error})
                changed = True
        if not any(item.closing for item in self._sessions.values()):
            self._timer.stop()
        if changed:
            self.state_changed.emit()
        if not self._sessions:
            self._shutdown_barrier.forget(self)
            self.settled.emit()

    @Slot()
    def _emergency_stop(self) -> None:
        # Normal exit is held by the shared barrier. aboutToQuit is only the last
        # best-effort cancellation if another path bypassed that barrier.
        self._begin_shutdown()


def window_capture_registry() -> WindowCaptureRegistry:
    """Get the app-owned registry without creating any native capture resource."""
    WindowCaptureRegistry._require_gui_thread()
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("window_registry_application_required")
    registry = getattr(app, "_capture_window_registry", None)
    if registry is None:
        registry = WindowCaptureRegistry(app)
        app._capture_window_registry = registry
    return registry
