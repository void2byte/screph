"""A single assigned window in the interactive session. No desktop or keyboard pass-through."""

from dataclasses import dataclass
from time import monotonic, time_ns

from .owner import ConditionDevice, DevicePort, SessionWitness
from .protocol import Interrupted, Refused, require
from .window_actions import (
    CLICKS, CLIPBOARD, CTRL_CLICK, DOUBLE_CLICK, DRAG, ESCAPE, FOCUS, HOTKEY, KEY, KEYBOARD, MOVE, RIGHT_CLICK,
    SCROLL, TEXT,
)
from .window_guard import GuardedInput, WindowGuard
from .window_resource_node import MountedWindow


@dataclass(frozen=True)
class _Identity:
    hwnd: int
    pid: int
    created_at: int


def _actuator(mode):
    from screph_input.actuation import create_gui_actuator
    from screph_input.backend_selection import configure_process_backend
    from screph_input.preflight import preflight_gui_actuation
    from screph_input.settings import load_input_emulation_settings

    settings = load_input_emulation_settings(allow_missing=False)
    require(mode == "faker_input" or mode == settings["connection_mode"], "window.backend_changed")
    config = dict(actuation_mode="live", allow_live_actuation=True,
                  allowed_input_backends=(mode,), focus_resume_policy="manual_return")
    ready = preflight_gui_actuation(config, _settings=dict(settings, connection_mode=mode))
    if not ready.ready:
        from screph_input.backend_qualification import qualify_gui_input_backend
        require(qualify_gui_input_backend(mode).ready, "window.package_unavailable")
    require(ready.ready and ready.backend == mode, "window.device_unavailable")
    configure_process_backend(mode)
    return create_gui_actuator(config)


class _WindowResource(GuardedInput, DevicePort):
    _mount = None

    def __init__(self, window, plan):
        from screph_process.windows_window_lifetime import WindowsWindowLifetime

        self._plan = plan
        self.resource = plan.resource
        self.operations = plan.operations
        self._mount = plan if isinstance(plan, MountedWindow) else None
        self._allowance = None
        self._title = window.title
        self.preparation_delivered = False
        require(window.process_id == plan.pid, "window.wrong_target")
        if self._mount:
            surface = self._mount.surface
            require(window.reference.native_id == surface.hwnd and window.class_name == surface.window_class,
                    "window.wrong_target")
        else:
            from .session_plan import PreparationWindow
            from .window_plan import ExitWindow, WindowAllowance

            self._allowance = WindowAllowance(plan)
            self._terminal_click = isinstance(plan, ExitWindow)
            surface = plan
            require(window.title.startswith(plan.title_prefix)
                    and (isinstance(plan, PreparationWindow) or window.title[len(plan.title_prefix):].strip()),
                    "window.wrong_target")
        require((window.rect.width, window.rect.height) == (surface.width, surface.height), "window.geometry")
        hwnd = self._hwnd = window.reference.native_id
        self._actuator = None
        try:
            self._lifetime = WindowsWindowLifetime(_Identity(hwnd, plan.pid, plan.created_at))
        except (OSError, RuntimeError, TimeoutError):
            raise Refused("window.process_changed") from None
        try:
            require(self._lifetime.alive(), "window.process_changed")
            if self._mount:
                self._mount.check_live()
            elif plan.verification:
                from .verification_node import check_surface
                check_surface(plan, hwnd)
            if self.operations:
                self._prepare(hwnd)
        except BaseException:
            self.close()
            raise

    def _prepare(self, hwnd):
        raise NotImplementedError

    @property
    def direct(self):
        return self._mount is not None

    def resume(self):
        self.check_frame()
        self._guard.resume()

    def metadata(self, binding, operation):
        require(self.direct and self._lifetime.alive(), "window.metadata_denied")
        return self._mount.metadata(binding, operation)

    def overlay(self, events):
        """overlay.draw: queue recognition labels for the node's overlay. Never waits or draws here."""
        from .window_overlay import check_events, renderer
        require(self.direct and check_events(events), "window.invalid_overlay")
        renderer(self._hwnd).push(events)
        return True

    def read(self, binding, function, args):
        """library.read: one listed read-only query. No device, no input grant needed."""
        require(self.direct and self._lifetime.alive(), "window.metadata_denied")
        from .window_reads import read
        return read(self._mount, binding, function, args)

    def _resolve(self, operation, arguments, binding):
        if self.direct:
            return self._mount.resolve(operation, arguments, binding)
        capability = self._allowance.check(operation)
        return capability.resolve(arguments, binding)

    def check_frame(self):
        require(self._lifetime.alive(), "window.process_changed")
        if self._mount:
            return self._mount.check_live()
        from .window_plan import ExitWindow, LauncherWindow

        if isinstance(self._plan, ExitWindow):
            from .exit_node import check_active
            from .ledger import journal_directory
            check_active(journal_directory(), self._plan)
        if isinstance(self._plan, LauncherWindow):
            from .launcher_node import check_active
            check_active(self._plan)
        if self._plan.verification:
            from .verification_node import check_surface
            check_surface(self._plan, self._hwnd)

    def _check_window(self, binding):
        self._plan.check_binding(binding)
        if self._mount:
            self._mount.check_live()
            require(self._lifetime.alive(), "window.target_changed")
            return

        import win32gui
        from .session_plan import PreparationWindow
        from .window_plan import ExitWindow, LauncherWindow

        if isinstance(self._plan, (LauncherWindow, PreparationWindow, ExitWindow)):
            from .window_identity import inspect_surface
            require(inspect_surface(self._hwnd, self._plan.pid).stamp == self._plan.stamp, "window.target_changed")
            if isinstance(self._plan, ExitWindow):
                from .exit_node import check_active
                from .ledger import journal_directory
                check_active(journal_directory(), self._plan)
            elif isinstance(self._plan, PreparationWindow):
                from . import preparation_node
                from .ledger import journal_directory
                preparation_node.check_active(journal_directory(), self._plan)
            else:
                from .launcher_node import check_active
                check_active(self._plan)
        require(self._lifetime.alive() and win32gui.GetWindowText(self._guard.hwnd) == self._title,
                "window.target_changed")

    def cancel(self):
        if self._actuator is not None:
            self._actuator.close()

    def close(self):
        try:
            self.cancel()
        finally:
            try:
                if self.direct and getattr(self, "_hwnd", None):
                    from . import window_overlay
                    window_overlay.close(self._hwnd)
                if hasattr(self, "_guard"):
                    self._guard.close()
                self.close_observer()
            finally:
                self._lifetime.close()


class SessionWindowDevice(_WindowResource, SessionWitness):
    """A read-only owner. Never initializes or calls the input backend."""

    def check_frame(self):
        from .session_node import check_surface

        super().check_frame()
        return check_surface(self._plan, self._hwnd)

    def verify_surface(self):
        from .ledger import journal_directory
        from .session_node import record_qualification

        record_qualification(journal_directory(), self._plan, self.check_frame())
        return self._plan.expires_at * 1_000_000_000 - time_ns()


class WindowDevice(_WindowResource):
    _terminal_click = False
    _presentation_coordinator = None
    input_warning_ms = None

    def __init__(self, window, plan, *, input_warning_timer=None, input_warning_ms=None):
        from screph_input.input_warning import InputWarning
        self._warning = InputWarning(input_warning_timer, input_warning_ms)
        super().__init__(window, plan)

    def close(self):
        try:
            super().close()
        finally:
            if self._presentation_coordinator is not None:
                self._presentation_coordinator.set_control_presentation(None)
                self._presentation_coordinator = None

    def supervise(self, grant, *, opening_deadline):
        witness = super().supervise(grant, opening_deadline=opening_deadline)
        # Wait for the indicator and optional countdown before the decision frame, even on a VM.
        deadline = monotonic() + 105 if opening_deadline is None else opening_deadline - 5
        try:
            self.input_warning_ms = self._actuator.prepare_admission(deadline=deadline, **self._warning.options())
        except Exception as error:
            raise Refused("window.input_admission_failed") from error
        require(monotonic() < deadline, "execution.open_deadline")
        self._guard.require_control()
        return witness

    def _prepare(self, hwnd):
        from screph_input.input_devices.emergency import input_safety_coordinator

        require(not self._plan.conditions, "window.invalid_backend")
        self._actuator = _actuator(self._plan.backend)
        self._guard = guard = WindowGuard(hwnd, self._plan.backend, "window", direct=self.direct)
        require(guard.identity and guard.identity[1] == self._plan.pid and self._lifetime.alive(), "window.window_owner")
        coordinator = input_safety_coordinator()
        guard.observe_pause(coordinator.pause)
        if self.direct:
            coordinator.set_control_presentation(guard.presentation_phase)
            self._presentation_coordinator = coordinator

    def _check(self, binding, points, *, at_start=False):
        self._check_window(binding)
        self._guard.check(binding, points, activate=False, at_start=at_start)

    def validate(self, operation, arguments, binding):
        capability, points = self._resolve(operation, arguments, binding)
        self._check(binding, points)
        if self.direct and capability.action in CLICKS and not capability.move:
            from screph_input.input_devices import desktop
            # Reject drift before preparing an action. The actuator checks again at the actual press.
            require(desktop.cursor_position() == points[0][:2], "window.pointer_changed")
        return capability, points

    def perform(self, operation, arguments, binding, checkpoint):
        from screph_input.input_devices import desktop
        from screph_input.pointer_progress import PointerProgress

        capability, points = self.validate(operation, arguments, binding)
        action = capability.action
        if not self.direct:
            self._allowance.consume(operation)
        progress = PointerProgress()
        dispatched = False

        def guard():
            nonlocal dispatched
            # After our own movement or first typed character, the OS input time has changed.
            # Keep checking the live owner, controls and pause latch on every dispatch.
            at_target = (bool(points) and action != MOVE and progress.phase == "applying"
                         or action == TEXT and dispatched)
            self._check(binding, points, at_start=at_target)
            checkpoint(progress.phase)
            # The first applying checkpoint may have blocked on a journal flush.
            if at_target or action in KEYBOARD:
                self._check(binding, points, at_start=at_target)
            dispatched = True
            if action in KEYBOARD:
                progress.release = "unknown"

        try:
            self._actuator.enable_cursor_takeover(pause_on_focus_loss=False)  # focus belongs to the application
            # Plan capabilities carry no motion or pacing options. Direct requests may.
            with _motion(getattr(capability, "motion", ())):
                self._dispatch(capability, points, action, guard, progress, lambda: dispatched, arguments, binding)
            expected = "not_held" if action in (MOVE, SCROLL, CLIPBOARD) else "confirmed"
            require(progress.release == expected, "window.release_unknown")
            # The actuator owns release. A key held by the user after its
            # return concerns the next request, not the completed one.
        except Exception as error:
            code = error.code if isinstance(error, Refused) else "window.input_failed"
            if not dispatched:
                raise Refused(code) from None
            raise Interrupted(code, progress.phase, progress.release) from None
        self.preparation_delivered = True
        try:
            self._guard.activity = settled_activity(desktop)
        except desktop.InputEmulationError:
            # This sample concerns only the next request, after confirmed release.
            self._guard.activity = None
        return progress.release

    def _dispatch(self, capability, points, action, guard, progress, dispatched, arguments, binding):
        from screph_input.input_devices import desktop

        options = dict(getattr(capability, "options", ()))
        if action == CLIPBOARD:
            from screph_input.windows_native.window_queries import set_clipboard_text
            progress.phase = "applying"
            guard()
            set_clipboard_text(capability.text)
            progress.release = "not_held"
        elif action in KEYBOARD:
            progress.phase = "applying"
            if action == TEXT:
                self._actuator.type_text(capability.text, profile="exact", error_correction=False,
                                         random_pauses=False, before_dispatch=guard)
            elif action == HOTKEY:
                require(self._actuator.press_hotkey(capability.modifiers, capability.key,
                                                    before_dispatch=guard) is True, "window.release_unknown")
            else:
                key = "ESC" if action == ESCAPE else capability.key
                # A physical letter alone must not imply a Shift chord on the serial driver.
                self._actuator.press_key(key.lower() if len(key) == 1 else key, 100, before_dispatch=guard)
            require(dispatched(), "window.input_failed")
            progress.release = "confirmed"
        elif action in CLICKS:
            self._actuator.click_area(points[0], before_dispatch=guard, progress=progress,
                                      move=capability.move if self.direct else True,
                                      button="right" if action == RIGHT_CLICK else "left",
                                      modifiers=("CTRL",) if action == CTRL_CLICK else (),
                                      clicks=2 if action == DOUBLE_CLICK else 1, terminal=self._terminal_click,
                                      **{"pause_before": 0, **options})
        elif action == MOVE:
            if capability.avoid:
                offset = binding.physical_point(0, 0)
                options["avoid"] = tuple(area.translated(*offset) for area in capability.avoid)
            progress.phase = "applying"
            self._actuator.move_to_area(points[0], before_dispatch=guard, **options)
        elif action == SCROLL:
            x, y, width, height = points[0]
            px, py = desktop.cursor_position()
            position = {} if x <= px < x + width and y <= py < y + height else dict(
                x=x + width // 2, y=y + height // 2)
            ticks = capability.ticks if getattr(capability, "ticks", None) is not None else arguments["ticks"]
            self._actuator.scroll(abs(ticks), direction="down" if ticks > 0 else "up",
                                  before_dispatch=guard, progress=progress, **position)
        elif action == DRAG:
            self._actuator.drag_from_to(*points, duration=capability.duration_ms / 1000,
                                        before_dispatch=guard, progress=progress)
        else:
            raise Refused("window.operation_denied")


# Our last HID report reaches the OS input queue after the library call returns. A key-up of
# FakerInput moved GetLastInputInfo after the sample that followed gui.key, and the next command
# was refused as operator activity.
# The observer only sees mouse reports, so wait until the OS input time is stable.
SETTLE_S, SETTLE_MAX_S, SETTLE_POLL_S = 0.08, 0.5, 0.01


def settled_activity(desktop, *, clock=None, sleep=None):
    """The OS input sample once our own reports have been processed: unchanged for SETTLE_S."""
    import time

    clock, sleep = clock or time.monotonic, sleep or time.sleep
    start = clock()
    current, since = desktop.input_activity(), start
    while True:
        now = clock()
        if now - since >= SETTLE_S or now - start >= SETTLE_MAX_S:
            return current
        sleep(SETTLE_POLL_S)
        sample = desktop.input_activity()
        if sample != current:
            current, since = sample, clock()


def _motion(motion):
    """straightened_motion() for this call only. Without a profile the library default applies."""
    from contextlib import nullcontext
    if not motion:
        return nullcontext()
    from screph_input.input_devices.motion import straightened_motion
    return straightened_motion(**dict(motion))


def _request_focus(hwnd):
    import ctypes
    from ctypes import wintypes

    request = ctypes.WinDLL("user32", use_last_error=True).SetForegroundWindow
    request.argtypes, request.restype = (wintypes.HWND,), wintypes.BOOL
    # The return of the OS request is not evidence that the effect took place.
    request(hwnd)


class WindowFocusDevice(_WindowResource, ConditionDevice):
    """No pointer, key, taskbar, restore or implicit retry. Reserve the same desktop resource."""

    conditions = (FOCUS,)

    def _prepare(self, hwnd):
        require(self._plan.conditions == self.conditions, "window.invalid_focus_plan")
        self._guard = guard = WindowGuard(hwnd, None, "window", direct=self.direct)
        require(guard.identity and guard.identity[1] == self._plan.pid and self._lifetime.alive(), "window.window_owner")

    def condition(self, operation, binding):
        require(operation == FOCUS, "execution.condition_denied")
        self._check_window(binding)
        return self._guard.focused(binding)

    def validate(self, operation, arguments, binding):
        self._resolve(operation, arguments, binding)
        self._check_window(binding)

    def perform(self, operation, arguments, binding, checkpoint):
        self._resolve(operation, arguments, binding)
        require(not self.condition(operation, binding), "window.already_focused")
        if not self.direct:
            self._allowance.consume(operation)
        checkpoint("applying")
        # A durable checkpoint can wait for disk. Revalidate the foreground after that wait.
        require(not self.condition(operation, binding), "window.already_focused")
        try:
            _request_focus(self._guard.hwnd)
        except Exception:
            raise Interrupted("window.focus_unknown", "applying", "not_held") from None
        return "not_held"
