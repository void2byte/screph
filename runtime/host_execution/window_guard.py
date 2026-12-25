"""Recheck the node's window identity, geometry and operator activity before dispatch.

Foreground, focus, occlusion and minimized state belong to the application.
Runtime never refuses input because of window state.
"""

import os
from time import perf_counter_ns

from .liveness import ControlLoss, SupervisedDevice
from .protocol import Refused, require


class GuardedInput(SupervisedDevice):
    """The device owns its observer until the ordinary input owner has closed."""

    _observer = None

    def supervise(self, grant, *, opening_deadline):
        if self._guard.backend != "faker_input":
            return None
        from .release_observer import ReleaseObserver

        require(self._observer is None, "execution.already_guarded")
        self._observer = ReleaseObserver(grant, self._guard.scope, opening_deadline=opening_deadline)
        self._guard.observer = self._observer
        return self._observer.binding

    def control_loss(self):
        return self._guard.control_loss() if self.operations else None

    def close_observer(self):
        if self._observer is not None:
            self._observer.close()
            self._observer = None


def _record_activity(previous, current, observer):
    """Evidence of a refusal for operator activity on the node. Never affects the decision."""
    try:
        import json
        from time import time

        from .ledger import journal_directory

        row = dict(at=time(), previous=previous, current=current, observer=observer is not None,
                   own_tick=getattr(observer, "_own_tick", None),
                   observer_loss=getattr(observer.loss(), "code", None) if observer is not None else None)
        with (journal_directory() / "operator-activity.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
    except Exception:
        pass


class WindowGuard:
    def __init__(self, hwnd, backend, scope, *, direct=False):
        from screph_input.input_devices import desktop

        self.hwnd, self.backend, self.scope = hwnd, backend, scope
        self.identity = desktop.window_identity(hwnd)
        self.activity = desktop.input_activity()
        self.original = desktop.foreground_identity()
        self._loss = self._pause = self._previous = self.observer = None
        self._direct = direct
        self._acknowledged = None
        self._quiet = None
        if direct:
            # Only on a new lease. A quiet sample cannot clear an earlier loss.
            self._exclusive(not desktop.input_busy() and desktop.input_activity() == self.activity,
                            "operator_active")

    def observe_pause(self, pause):
        """Use the library's live activity check for direct leases, without its countdown."""
        require(self._pause is None)
        self._previous = pause.last_request
        self._pause = pause
        self._exclusive(not pause.requested.is_set(), "operator_paused" if self._direct else "operator_active")
        if self._direct:
            self._quiet = pause.QUIET_SECONDS
            pause.QUIET_SECONDS = 0

    def close(self):
        if self._quiet is not None:
            self._pause.QUIET_SECONDS = self._quiet
            self._quiet = None

    def control_loss(self):
        # No OS calls here. The independent watchdog must also work during a held operation.
        loss = self.observer.loss() if self.observer else None
        if loss and loss.code != self.scope + ".operator_active":
            return loss
        if self._loss is not None and self._loss.code == self.scope + ".window_owner":
            return self._loss
        if self._pause is not None:
            record = self._pause.last_request
            if record is not self._previous:
                observed, reason = record
                if self._direct and self._pause.status()["phase"] == "manual_pause":
                    return ControlLoss(self.scope + ".operator_paused", observed)
                return self._loss or ControlLoss(self.scope + ".operator_active", observed)
        return self._loss or (loss if loss is not self._acknowledged else None)

    def presentation_phase(self):
        loss = self.control_loss()
        if loss is None:
            return None
        return {
            "window.operator_active": "operator_active",
            "window.operator_paused": "manual_pause",
            "window.control_pending": "waiting_control",
        }.get(loss.code, "control_unavailable")

    def resume(self):
        """One passive sample on the serial lane. Never clear a manual pause or a device failure."""
        from screph_input.input_devices import desktop

        require(self._direct, "window.input_required")
        current = self.control_loss()
        if current is None or current.code != "window.operator_active":
            return
        observed = self.observer.loss() if self.observer else None
        if observed and observed.code != "window.operator_active":
            return
        previous = self._pause.last_request if self._pause else None
        activity = desktop.input_activity()
        if desktop.input_busy() or desktop.input_activity() != activity:
            return
        require(desktop.window_identity(self.hwnd) == self.identity, "window.window_owner")
        # Focus belongs to the application: it reads `foreground` and asks for window.focus.
        foreground = desktop.foreground_identity()
        if self._pause:
            if self._pause.requested.is_set():
                # observe() preserves the library's manual toggle and takes its lock.
                # A changed activity marker still requires another sample.
                self._pause.observe(activity, target_ready=True)
            if self._pause.last_request is not previous or self._pause.requested.is_set():
                return
        self.original = foreground
        self.activity = activity
        self._acknowledged = observed
        self._previous = previous
        self._loss = None

    def _exclusive(self, condition, reason):
        if not condition and self._loss is None:
            # A transient observer delay or manual toggle is reported by
            # control_loss() itself. Copying it here would make it permanent.
            self._loss = ControlLoss(self.scope + "." + reason, perf_counter_ns())
        self.require_control()

    def require_control(self):
        loss = self.control_loss()
        if loss is not None:
            raise Refused(loss.code)

    def check(self, binding, points, *, activate, at_start=False):
        from screph_input.backend_selection import process_backend

        require(self.backend is not None and process_backend() == self.backend, self.scope + ".backend_changed")
        self._surface(binding, points, activate=activate, at_start=at_start)

    def focused(self, binding) -> bool:
        """For a focus-only lease. Whatever window is in front, the application asked for focus."""
        from screph_input.input_devices import desktop

        require(self.backend is None, self.scope + ".input_required")
        current = desktop.foreground_identity()
        active = current == self.identity
        self._surface(binding, (), activate=not active, at_start=False)
        return active

    def _unchanged_activity(self, desktop):
        """No input since the last sample, or only our own pointer report.

        A FakerInput release or close sends a zero mouse report that moves the OS
        input tick. The observer separates our pointer from a
        foreign one. Without an observer every change remains operator activity.
        """
        current = desktop.input_activity()
        if current == self.activity:
            return True
        if (self.observer is None or self.activity is None or current[1]
                or desktop.focus_controls_held() or not self.observer.explains(current[0])):
            _record_activity(self.activity, current, self.observer)
            return False
        self.activity = current
        return True

    def _surface(self, binding, points, *, activate, at_start):
        import win32gui as gui
        from runtime.host_capture._interactive import require_console
        from screph_capture.contracts import PhysicalRect
        from screph_capture.win32_targets import get_window_capture_rect
        from screph_input.input_devices import desktop
        from screph_input.input_devices.windows_coordinates import physical_coordinates

        require_console(os.getpid())
        self._exclusive(desktop.window_identity(self.hwnd) == self.identity, "window_owner")
        # No foreground requirement: the application reads `foreground` and asks for focus.
        self._exclusive(not desktop.focus_controls_held(), "operator_active")
        if not at_start:
            self._exclusive(self._unchanged_activity(desktop), "operator_active")
        with physical_coordinates():
            # WGC excludes the invisible resize border on maximized windows.
            expected_rect = PhysicalRect(binding.left, binding.top, binding.width, binding.height)
            # A minimized window has no frame geometry. Restoring it is the application's decision.
            if not gui.IsIconic(self.hwnd):
                require(get_window_capture_rect(self.hwnd) == expected_rect, self.scope + ".geometry")
            # No hit test: a click beside the window costs the application less than a refused command.
