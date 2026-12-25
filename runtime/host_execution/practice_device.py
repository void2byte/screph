"""One user-approved Windows drag. Only the test surface created by this worker can receive it."""

from __future__ import annotations

import os
from time import monotonic, sleep

from . import recipe
from .drag import DRAG
from .window_guard import GuardedInput, WindowGuard
from .protocol import Interrupted, Refused, require

_BACKEND = "faker_input"
_CONFIG = dict(actuation_mode="live", allow_live_actuation=True,
               allowed_input_backends=(_BACKEND,), focus_resume_policy="manual_return")


class PracticeDevice(GuardedInput):
    resource = recipe.RESOURCE

    def __init__(self, window, *, permission):
        require(permission in recipe.PERMISSIONS, "practice.no_permission")
        self._allowed = permission != recipe.STOP_ONLY
        self._actuator = None
        if not self._allowed:
            self.operations = ()
            return

        from screph_input.actuation import create_gui_actuator
        from screph_input.backend_selection import configure_process_backend
        from screph_input.preflight import preflight_gui_actuation
        from screph_input.input_devices.emergency import input_safety_coordinator

        self._guard = guard = WindowGuard(window.hwnd, _BACKEND, "practice")
        require(guard.identity and guard.identity[1] == os.getpid(), "practice.window_owner")
        self._activate = permission == recipe.ACTIVATE_TRANSFER and guard.original != guard.identity
        self.operations = (recipe.ACTIVATE, DRAG) if self._activate else (DRAG,)
        configure_process_backend(_BACKEND)
        readiness = preflight_gui_actuation(_CONFIG)
        require(readiness.ready and readiness.backend == _BACKEND, "practice.device_unavailable")
        guard.observe_pause(input_safety_coordinator().pause)
        self._actuator = create_gui_actuator(_CONFIG)

    def validate(self, operation, arguments, binding):
        require(self._allowed and operation == (recipe.ACTIVATE if self._activate else DRAG),
                "practice.no_permission")
        self._guard.check(binding, recipe.placement(operation, arguments, binding), activate=self._activate)

    def perform(self, operation, arguments, binding, checkpoint):
        from screph_input.pointer_progress import PointerProgress
        from screph_input.input_devices import desktop

        self.validate(operation, arguments, binding)
        activate = self._activate
        self._allowed = False
        points = recipe.placement(operation, arguments, binding)
        progress = PointerProgress()
        dispatched = False

        def guard():
            nonlocal dispatched
            self._guard.check(binding, points, activate=activate, at_start=progress.phase == "applying")
            checkpoint(progress.phase)
            dispatched = True

        try:
            self._actuator.enable_cursor_takeover(pause_on_focus_loss=False)
            if activate:
                self._actuator.click_area(points[0], before_dispatch=guard, progress=progress, pause_before=0)
            else:
                self._actuator.drag_from_to(*points, before_dispatch=guard, progress=progress)
            require(progress.release == "confirmed", "practice.release_unknown")
            deadline = monotonic() + 1
            while desktop.mouse_button_held("left"):
                require(monotonic() < deadline, "practice.button_held")
                sleep(.02)
            self._guard.require_control()
            if activate:
                self._guard.activity = desktop.input_activity()
                self._activate, self._allowed = False, True
            return "confirmed"
        except Exception as error:
            code = error.code if isinstance(error, Refused) else "practice.input_failed"
            if not dispatched:
                raise Refused(code) from None
            release = "unknown" if code == "practice.button_held" else progress.release
            raise Interrupted(code, progress.phase, release) from None

    def cancel(self):
        if self._actuator is not None:
            self._actuator.close()

    def close(self):
        try:
            self.cancel()
        finally:
            self.close_observer()
