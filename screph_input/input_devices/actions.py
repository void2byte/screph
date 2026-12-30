"""Owned, cancellable input actions behind the common function interface."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import random
import logging
import threading
import time

from .capabilities import MODIFIER_RELEASE_S, MODIFIER_SETTLE_S, click_modifiers, integer, nonnegative_seconds, positive_factor
from .errors import InputCancelled, InputEmulationError, InputTargetChanged
from .keyboard_operations import _get_typing_speed_for_char, _get_typo_for_char, _should_make_typo
from .mouse_operations import _get_random_point_in_area, move_target_point, parse_area, parse_avoid_areas
from .protocol import MOVE_PRECISION_PX
from .text_mapping import text_keys
from .wrapper import InputEmulatorWrapper
from .track_preparation import wait_for_tracks
from .emergency import InputEmergencyStopped, input_safety_coordinator
from screph_input.input_devices import windows_keyboard_layout, desktop
from .pause import InputMotionInterrupted, validate_focus_resume_policy
from .. import observation_events as input_observation_events
from screph_input.input_log import configure_from_environment, note
from screph_input.pointer_progress import PointerProgress
from screph_input.input_warning import InputWarning

# Keyboard/mouse sequences for the same process must never interleave. Each
# controller still owns its handles: closing one cannot close another's handle.
_INPUT_OPERATION_LOCK = threading.RLock()
CLICK_HOLD_JITTER = 0.15
# Release to the next press. The window owner repeats its checks inside this gap (60-70 ms on a busy node),
# and an application can ignore double clicks whose presses are 345-366 ms apart. Manual ones take 90-260 ms.
DEFAULT_MULTI_CLICK_INTERVAL = 0.05


def _pointer_pause_s(value: float | None, name: str) -> float:
    """Each omitted click or drag pause is 50 ms ±10%. Explicit timings stay exact."""
    return random.uniform(.045, .055) if value is None else nonnegative_seconds(value, name)


def _click_hold_s(settings) -> float:
    """The setting ``click_hold_s`` varied by +-15 %: the target polls the button once per frame and a press
    shorter than its frame is lost. Keep hold + DEFAULT_MULTI_CLICK_INTERVAL short for a double click."""
    from screph_input.settings_specs import CLICK_HOLD_SPEC
    hold = float(CLICK_HOLD_SPEC.validate(settings.get("click_hold_s", CLICK_HOLD_SPEC.default_value())))
    return hold * random.uniform(1 - CLICK_HOLD_JITTER, 1 + CLICK_HOLD_JITTER)


class InputActions:
    """Internal owner; callers continue to use the backend-neutral public API."""

    def __init__(self, *, emulator=None, preflight=None, focus_resume_policy='auto',
                 input_warning_timer=None, input_warning_ms=None, track_preparation=None):
        self._warning = InputWarning(input_warning_timer, input_warning_ms)
        self._track_preparation = track_preparation
        configure_from_environment()
        self.input_emulator = emulator if emulator is not None else InputEmulatorWrapper()
        self._preflight = preflight
        self._focus_resume_policy = validate_focus_resume_policy(focus_resume_policy)
        self._cancel = threading.Event()
        self._lock = threading.RLock()
        self._active = False
        self._owned_device = None
        self._cleaned = False
        self._prepared = False
        self._typing_factor_override = None
        self._monitor = None
        self._observation = None
        self._action_takeover_count = 0
        self._safety = input_safety_coordinator()
        self._safety.register(self)
        self._admission = None
        self._terminal = False

    def prepare_admission(self, *, deadline, input_warning_timer=None, input_warning_ms=None):
        """Finish the visible warning before the caller acquires a decision frame. No device or input."""
        self._check()
        warning = self._warning.override(input_warning_timer=input_warning_timer, input_warning_ms=input_warning_ms)
        ticket = self._safety.reserve_ticket(receiver=self, warning=warning)
        self._safety.ensure_ready()
        self._safety.wait_until_armed(ticket, cancel_event=self._cancel, deadline=deadline)
        self.prepare_mouse_tracks(deadline=deadline)
        self._safety.check_admission(ticket)
        self._admission = ticket
        return ticket.warning_ms

    def prepare_mouse_tracks(self, *, deadline=None):
        job = self._track_preparation
        if job is not None:
            wait_for_tracks(job, self._check, deadline=deadline)

    def enable_cursor_takeover(self, enabled=True, *, pause_on_focus_loss=False):
        """Configure the shared safety owner without opening an input device."""
        self._check()
        self._safety.enable_cursor_takeover(enabled,pause_on_focus_loss=pause_on_focus_loss)
        if enabled:
            self._safety.pause.set_resume_target(desktop.foreground_identity(), policy=self._focus_resume_policy)
            self._sample_takeover()
        self._start_control_monitor()

    def _start_control_monitor(self):
        if self._monitor is not None:
            return
        from ..control_state import GuiControlStateReader
        reader = GuiControlStateReader.from_environment()
        if reader is None and not self._safety.pause.cursor_takeover_enabled:
            return
        if reader is not None and reader.stop_requested():
            note("session cancelled: stop was already requested in the control state")
            self._cancel.set()
            self._check()

        def monitor():
            # Holds the safety lock for each 50 ms sample; see thread_priority.
            from .thread_priority import input_pacing_priority
            with input_pacing_priority():
                _monitor_loop()

        def _monitor_loop():
            while not self._cancel.wait(0.05):
                if reader is not None and reader.stop_requested():
                    note("session closing: stop requested in the control state")
                    try:
                        self.close()
                    except InputEmulationError:
                        logging.getLogger(__name__).warning("Input cancellation cleanup remains pending")
                    return
                try:
                    if self._safety.pause.resume_target is None:
                        continue  # No admitted target/idle anchor yet.
                    self._sample_takeover()
                    # A script may be waiting for CV or sleeping outside input.
                    # Maintain the same quiet/foreground gate without actuating.
                    if not self._active and self._safety.pause.requested.is_set():
                        self._observe_pause()
                except Exception as exc:
                    note("takeover observation failed, latching: %r", exc, level=logging.ERROR, exc_info=True)
                    self._safety.platform_failed("Cursor takeover observation unavailable: " + str(exc))
                    self._safety.service_latch()
                    return
        self._monitor = threading.Thread(target=monitor, name="input-stop-monitor", daemon=True)
        self._monitor.start()

    def _check(self):
        if self._cancel.is_set():
            raise InputCancelled("Input session is closed")
        self._safety.check()

    def _sample_takeover(self):
        self._safety.sample_cursor_takeover()

    def _observe_pause(self):
        activity, held = desktop.input_activity()
        target = self._safety.pause.resume_target
        target_ready = (target is not None and desktop.foreground_identity() == target)
        self._safety.pause.observe(activity, mouse_held=held, target_ready=target_ready)

    def wait_for_resume(self):
        """Wait for quiet; an explicitly registered focus sequence can use this owner's ticket."""
        self._check()
        self._pause_checkpoint()
        self._check()

    def _pause_checkpoint(self):
        self._sample_takeover()
        pause = self._safety.pause
        pause.require_current_target()
        if not pause.requested.is_set():
            return
        device = self._owned_device
        if device is not None and (getattr(device, "_pressed_keys", ()) or
                                   getattr(device, "_pressed_mouse_buttons", ())):
            return  # Finish the bounded key/click release before waiting.
        started = time.perf_counter()
        try:
            while pause.requested.is_set():
                self._check()
                self._sample_takeover()
                self._observe_pause()
                if pause.requested.is_set() and pause.focus_sequence is not None:
                    from .focus_sequence import restore_focus_sequence
                    if device is not None:
                        restore_focus_sequence(self, device)
                    elif pause.status()['phase'] == 'restoring_focus' and not self._active:
                        # A between-actions checkpoint has no ticket. Acquire one through the
                        # normal owner; its inner checkpoint runs the same callback on that device.
                        with self._action('restore_focus'):
                            pass
                if pause.requested.is_set():
                    self._safety.wait(pause.POLL_SECONDS, cancel_event=self._cancel)
            pause.require_current_target()
            self._check()
        finally:
            if self._observation is not None:
                self._observation.paused(time.perf_counter() - started)

    def _move_to(self, device, point, before_dispatch=None, *, avoid=()):
        # Only unheld motion is replanned. Never repeat a click, key or drag.
        while True:
            self._guard_dispatch(before_dispatch)
            try:
                self._observe_dispatch('move')
                with self._safety.pause.cursor_motion():
                    if avoid:
                        return device.move_to(*point, avoid=avoid)
                    return device.move_to(*point)
            except InputMotionInterrupted:
                if (not self._safety.pause.requested.is_set() or
                    getattr(device, "_pressed_keys", ()) or getattr(device, "_pressed_mouse_buttons", ())):
                    raise
                self._pause_checkpoint()
                if self._observation is not None:
                    self._observation.movement_replanned()

    def _wait(self, seconds: float):
        self._check()
        self._pause_checkpoint()
        self._safety.wait(seconds, cancel_event=self._cancel)
        self._pause_checkpoint()

    def _guard_dispatch(self, before_dispatch):
        while True:
            self._check()
            self._pause_checkpoint()
            if before_dispatch is not None:
                before_dispatch()
                self._check()
            self._sample_takeover()
            if not self._safety.pause.requested.is_set():
                return
            # A pause may arrive while the caller validates its target. After
            # waiting, that validation must run again before the effect.

    def _require_cursor_at(self, device, point, effect, *, path_start=None, reposition_on_takeover=False):
        current = device.get_cursor_position()
        self._check()
        targets = (point, path_start) if path_start is not None and path_start != point else (point,)
        for target in targets:
            if all(abs(actual - expected) <= MOVE_PRECISION_PX for actual, expected in zip(current, target)):
                continue
            if self._safety.pause.takeover_count != self._action_takeover_count:
                if reposition_on_takeover:
                    return False
                raise InputMotionInterrupted(
                    f"Input cursor changed during user takeover before {effect}; reassess target"
                )
            raise InputEmulationError(
                f"Input cursor moved away before {effect}: target={target}, current={current}"
            )
        return True

    @contextmanager
    def _action(self, action, timer=None, ms=None):
        self._check()
        if self._terminal:
            raise InputCancelled("Terminal input was already dispatched")
        warning = self._warning.override(input_warning_timer=timer, input_warning_ms=ms)
        if self._admission is not None and (timer is not None or ms is not None):
            if warning.effective_ms() != self._admission.warning_ms:
                raise InputEmulationError("Set the warning before preparing an admission")
        observation = None
        status = "returned"
        try:
            with self._safety.operation_scope(self, self._cancel, warning, self._admission):
                self.prepare_mouse_tracks()
                with self._owned_action() as resolved:
                    if self._track_preparation is not None:
                        resolved[0].adopt_mouse_tracks(*self._track_preparation.result())
                        self._track_preparation = None
                    observation = input_observation_events.begin_action(action)
                    self._observation = observation
                    movement_sequence = getattr(resolved[0], 'movement_diagnostic_sequence', 0)
                    try:
                        yield resolved
                    finally:
                        if observation is not None:
                            self._complete_input_diagnostic(observation, resolved, movement_sequence)
                            observation.complete()
                        self._observation = None
        except BaseException:
            status = "failed"
            raise
        finally:
            if observation is not None:
                observation.finish(status)

    def _observe_dispatch(self, phase='unspecified'):
        if self._observation is not None:
            self._observation.dispatch(phase)

    @staticmethod
    def _complete_input_diagnostic(observation, resolved, movement_sequence):
        # Read memory only before the operation owner closes its transport.
        # Best-effort evidence must never affect input, cleanup or retry rules.
        try:
            device, settings = resolved
            recent = getattr(device, 'recent_movement_diagnostics', None)
            transport = getattr(device, 'transport', None)
            observation.diagnostics(dict(
                settings={key: settings.get(key) for key in (
                    'connection_mode', 'replay_timeout_multiplier', 'ack_timeout_multiplier')},
                effective_replay_timeout_multiplier=getattr(device, '_replay_timeout_multiplier', None),
                effective_ack_timeout_multiplier=getattr(transport, 'ack_timeout_multiplier', None),
                movements=recent(movement_sequence) if callable(recent) else None,
                last_exchange=getattr(transport, 'last_exchange_diagnostic', None)))
        except Exception:
            pass

    @contextmanager
    def _owned_action(self):
        self._check()
        with self._lock:
            self._check()
            self._start_control_monitor()
            if self._active:
                raise InputEmulationError("Input actions cannot be nested")
            while not _INPUT_OPERATION_LOCK.acquire(timeout=0.05):
                self._check()
            operation_error = None
            try:
                self._check()
                if self._terminal:
                    raise InputCancelled("Terminal input was already dispatched")
                self._active = True
                self._prepared = False
                with self.input_emulator.action(self._cancel) as resolved:
                    self._owned_device = resolved[0]
                    self._owned_settings = resolved[1]
                    if self._safety.pause.status()["reason"] != "user_takeover":
                        self._action_takeover_count = self._safety.pause.takeover_count
                    self._safety.pause.set_resume_target(desktop.foreground_identity(), policy=self._focus_resume_policy)
                    self._pause_checkpoint()
                    yield resolved
                    self._check()
            except BaseException as exc:
                operation_error = exc
                if self._prepared and not isinstance(exc, (InputEmergencyStopped, InputMotionInterrupted, InputTargetChanged)):
                    if not self._cancel.is_set():
                        note("session cancelled: a prepared action failed with %s: %s; every later input "
                             "of this session is refused", type(exc).__name__, exc,
                             level=logging.ERROR, exc_info=exc if isinstance(exc, Exception) else None)
                    self._cancel.set()
                else:
                    note("action ended with %s: %s (session kept)", type(exc).__name__, exc,
                         level=logging.WARNING)
                raise
            finally:
                self._owned_device = None
                self._owned_settings = None
                self._active = False
                try:
                    if self._cancel.is_set():
                        try:
                            self._cleanup()
                        except Exception as cleanup_error:
                            if operation_error is None:
                                raise
                            operation_error.add_note("Input cleanup remains incomplete; retry cleanup_owner.close().")
                            operation_error.cleanup_owner = self
                            operation_error.cleanup_error = cleanup_error
                finally:
                    _INPUT_OPERATION_LOCK.release()

    def _prepare(self, device, settings):
        self._check()
        if self._preflight is not None:
            self._preflight(settings)
        self._check()
        self._prepared = True
        device.initialize()
        if self._typing_factor_override is not None:
            device.set_typing_speed_factor(self._typing_factor_override)

    def _cleanup(self):
        if not self._cleaned:
            self.input_emulator.cleanup()
            self._cleaned = True

    def close(self):
        if not self._cancel.is_set():
            import traceback
            note("session close requested on thread %s (active action: %s); caller:\n%s",
                 threading.current_thread().name, self._active,
                 "".join(traceback.format_stack(limit=8)), level=logging.WARNING)
        self._cancel.set()
        self._safety.stop_receiving(self)
        with self._lock:
            if self._track_preparation is not None:
                self._track_preparation.cancel()
                self._track_preparation = None
            # Reentrant close from the active action requests cancellation. The
            # action's finally block releases held input and closes its handles.
            if self._active:
                raise InputEmulationError("Input cleanup is pending while an action is active")
            with _INPUT_OPERATION_LOCK:
                self._cleanup()
        monitor = self._monitor
        if monitor is not None and monitor is not threading.current_thread():
            monitor.join(timeout=0.5)
        if monitor is not None and monitor.is_alive():
            raise InputEmulationError("Input cancellation monitor cleanup is pending")

    def release_for_emergency(self):
        # Same lock order as a normal action. The revoked generation makes
        # queued actions leave without opening/reopening any implementation.
        with self._lock:
            with _INPUT_OPERATION_LOCK:
                return self.input_emulator.release_for_emergency()

    def recover_held_input(self, *, expected_device, before_connect):
        """Explicit release-only recovery after exact prior process exit.

        Safety release does not arm ordinary input and remains available while
        latched. The execution host proves exact prior exit/exclusive ownership.
        This owner pins settings and the exact device; its transport accepts only
        HELLO, heartbeat and RELEASE_ALL. It never clears the safety generation.
        """
        if not callable(before_connect) or type(expected_device) is not dict:
            raise TypeError('Exact device and trusted recovery admission callback required')
        receipt = dict(operation='recover_held_input', cleanup_complete=False, effects='release_only')
        self._recovery_receipt = receipt
        self._recovery_transport = None
        primary = None
        with self._lock:
            if self._active:
                raise InputEmulationError('Active input must be drained by its original owner')
            self._cancel.set()  # This receiver can never admit ordinary input.
            self._safety.stop_receiving(self)
            with _INPUT_OPERATION_LOCK:
                try:
                    with self.input_emulator.action(self._cancel) as (device, settings):
                        if settings['connection_mode'] != 'hid':
                            raise InputEmulationError('Confirmed recovery is qualified for selected Arduino HID only')
                        from .hid_transport import HidDeviceSelector, resolve_hid_control_device
                        selector = HidDeviceSelector.from_settings(settings)
                        resolved = resolve_hid_control_device(selector)
                        actual = dict(selector=list(selector.signature), device_path_hex=bytes(resolved['path']).hex())
                        if actual != expected_device:
                            raise InputEmulationError('Recovery device identity differs from the reviewed selection')
                        admission = before_connect()
                        if (type(admission) is not dict or admission.get('previous_process_exited') is not True
                                or admission.get('parallel_producers_absent') is not True
                                or type(admission.get('previous_process_identity')) is not dict):
                            raise InputEmulationError('Recovery requires exact prior exit and exclusive producer admission')
                        receipt.update(device=actual, admission=admission)
                        try:
                            device.open_release_recovery(actual)
                        finally:
                            self._recovery_transport = device.transport
                except BaseException as error:
                    primary = error
                try:
                    self._cleanup()  # Existing F2 ACK, native close and heartbeat drain.
                except BaseException as cleanup:
                    if primary is None:
                        primary = cleanup
                    else:
                        primary.add_note('Recovery cleanup also failed: ' + str(cleanup))
        receipt = self.recovery_cleanup_receipt()
        if primary is not None:
            primary.cleanup_owner = self
            primary.recovery_receipt = receipt
            raise primary
        if receipt.get('cleanup_complete') is not True:
            error = InputEmulationError('Recovery release/closure is unconfirmed')
            error.cleanup_owner = self; error.recovery_receipt = receipt
            raise error
        return receipt

    def recovery_cleanup_receipt(self):
        """Fresh proof after an explicit close retry on this retained owner."""
        receipt = dict(getattr(self, '_recovery_receipt', {}))
        transport = getattr(self, '_recovery_transport', None)
        if transport is not None:
            proof = transport.cleanup_receipt()
            receipt['transport'] = proof
            receipt['cleanup_complete'] = all(proof[k] is True for k in
                ('release_required', 'release_confirmed', 'native_closed', 'heartbeat_stopped'))
        return receipt

    @property
    def input_receiving(self):
        return not self._cancel.is_set()

    @staticmethod
    @contextmanager
    def _hold_button(device, button, progress):
        progress.phase, progress.release = "press", "unknown"
        try:
            device.mouse_down(button)
            yield
        finally:
            if device.mouse_up(button) is True:
                progress.release = "confirmed"

    @staticmethod
    def _release_modifier(device, modifier, progress):
        # A mouse-up alone does not settle a chord. Preserve any earlier uncertainty.
        prior, progress.release = progress.release, "unknown"
        if device.key_up(modifier) is True:
            progress.release = prior

    def click_in_area(self, area, button="left", clicks=1, interval=0.0,
                      pause_before=None, pause_after=None, *, before_dispatch=None, move=True, modifiers=(),
                      progress=None, terminal=False, input_warning_timer=None, input_warning_ms=None):
        """Click through the selected device, rechecking caller authority late.

        The synchronous guard runs under the operation lock after preparation,
        before movement and immediately before each button press. It must only
        validate current authority; an exception aborts without that press.
        With move=False the exact 1x1 point must already contain the cursor;
        only the per-press guard runs, and drift is rejected rather than chased.
        """
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        modifiers = click_modifiers(modifiers)
        area = parse_area(area)
        if type(move) is not bool or (not move and area.bounds[2:] != (1, 1)):
            raise ValueError("A stationary click requires an exact 1x1 target and boolean move")
        clicks = integer(clicks, "click count", minimum=1)
        tracked = progress is not None
        if type(terminal) is not bool or (terminal and (not tracked or clicks != 1 or button != "left"
                                                       or modifiers or before_dispatch is None)):
            raise ValueError("Terminal input requires a single guarded left click")
        if tracked and (clicks > 2 or (clicks > 1 and modifiers)):
            raise ValueError("PointerProgress covers one click or one unmodified double click")
        progress = PointerProgress._begin(progress)
        interval = nonnegative_seconds(interval, "click interval")
        before = _pointer_pause_s(pause_before, "pause before")
        after = _pointer_pause_s(pause_after, "pause after")
        point = _get_random_point_in_area(area)
        note("click begin: target=%s button=%s clicks=%s move=%s modifiers=%s", point, button, clicks,
             move, list(modifiers), level=logging.DEBUG)
        with self._action("click", input_warning_timer, input_warning_ms) as (device, settings):
            button = device.capabilities.require_button(button)
            for modifier in modifiers:
                device.validate_key(modifier)
            device.validate_target(*point)
            self._prepare(device, settings)
            movement_takeover_count = self._safety.pause.takeover_count
            if move:
                progress.phase = "moving"
                self._move_to(device, point, before_dispatch)
            else:
                self._require_cursor_at(device, point, "stationary click preparation")
            self._wait(before)
            for index in range(clicks):
                self._check()
                progress.phase = "applying"
                self._guard_dispatch(before_dispatch)
                can_reposition = (move and index == 0
                                  and self._safety.pause.takeover_count != movement_takeover_count)
                if not self._require_cursor_at(device, point, "button press",
                                               reposition_on_takeover=can_reposition):
                    # This check precedes even the first modifier key-down.
                    self._move_to(device, point, before_dispatch)
                    self._guard_dispatch(before_dispatch)
                    self._require_cursor_at(device, point, "button press")
                with ExitStack() as held:
                    for modifier_index, modifier in enumerate(modifiers):
                        self._check()
                        progress.phase, progress.release = "press", "unknown"
                        held.callback(self._release_modifier, device, modifier, progress)
                        if modifier_index == 0:
                            self._observe_dispatch('key_down')
                        device.key_down(modifier)
                    if modifiers:
                        self._wait(MODIFIER_SETTLE_S)
                    if not modifiers:
                        self._observe_dispatch('mouse_down')
                    with self._hold_button(device, button, progress):
                        if terminal:
                            # The last press can destroy its own foreground window. There is only
                            # release left. Keep any existing pause, takeover detector and STOP.
                            self._terminal = True
                            self._safety.pause.set_resume_target(None, policy=self._focus_resume_policy)
                        self._wait(_click_hold_s(settings))
                    progress.phase = "clicked"
                    if modifiers:
                        self._wait(MODIFIER_RELEASE_S)
                if tracked and progress.release != "confirmed" and index + 1 < clicks:
                    raise InputEmulationError("Button release not confirmed before second click")
                if index + 1 < clicks:
                    self._wait(interval or DEFAULT_MULTI_CLICK_INTERVAL)
            self._wait(after)
        return point

    def move_to_area(self, area, pause_after=0.0, *, avoid=None, before_dispatch=None,
                     input_warning_timer=None, input_warning_ms=None):
        """Check authority after preparation and immediately before movement."""
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        obstacles = parse_avoid_areas(avoid)
        point = move_target_point(parse_area(area), obstacles)
        after = nonnegative_seconds(pause_after, "pause after")
        with self._action("move", input_warning_timer, input_warning_ms) as (device, settings):
            device.validate_target(*point)
            self._prepare(device, settings)
            self._move_to(device, point, before_dispatch, avoid=obstacles)
            self._wait(after)
        return point

    def move_to(self, x, y, *, avoid=None, input_warning_timer=None, input_warning_ms=None):
        point = (integer(x, "x coordinate"), integer(y, "y coordinate"))
        obstacles = parse_avoid_areas(avoid)
        with self._action("move", input_warning_timer, input_warning_ms) as (device, settings):
            device.validate_target(*point)
            self._prepare(device, settings)
            self._move_to(device, point, avoid=obstacles)

    def move_relative(self, dx, dy, *, avoid=None, input_warning_timer=None, input_warning_ms=None):
        delta = (integer(dx, "x displacement"), integer(dy, "y displacement"))
        obstacles = parse_avoid_areas(avoid)
        with self._action("move", input_warning_timer, input_warning_ms) as (device, settings):
            if not device.capabilities.relative_motion:
                raise InputEmulationError("Selected input implementation does not support relative movement")
            self._prepare(device, settings)
            current = device.get_cursor_position()
            self._move_to(device, (current[0] + delta[0], current[1] + delta[1]), avoid=obstacles)

    def get_cursor_position(self):
        """Read the current device, including from a late dispatch guard.

        The reentrant lock admits the active action's own thread only. Another
        thread waits for that action to finish, and mutating nested actions
        remain forbidden. A guard read neither resolves another device nor
        initializes one or starts another input command.
        """
        with self._lock:
            self._check()
            if self._active:
                if self._owned_device is None:
                    raise InputEmulationError("Input device ownership is not ready")
                point = self._owned_device.get_cursor_position()
                self._check()
                return point
            # Passive observation opens no receiving input session or ticket.
            with self._owned_action() as (device, _settings):
                point = device.get_cursor_position()
                self._check()
                return point

    def type_text(self, text, typing_speed="medium", error_correction=None,
                  random_pauses=None, profile=None, *, before_dispatch=None,
                  input_warning_timer=None, input_warning_ms=None):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        speeds = {"slow": 2.0, "medium": 1.0, "fast": 0.5}
        if typing_speed not in speeds:
            raise ValueError(f"Unsupported typing speed: {typing_speed!r}")
        if not isinstance(text, str):
            raise TypeError("Text must be a string")
        for flag in (error_correction, random_pauses):
            if flag is not None and not isinstance(flag, bool):
                raise TypeError("Typing options must be booleans")
        with self._action("text", input_warning_timer, input_warning_ms) as (device, settings):
            mode = profile or settings.get("typing_profile", "exact")
            if mode not in {"exact", "humanlike"}:
                raise ValueError(f"Unknown typing profile: {mode!r}")
            layout = settings.get("keyboard_layout", "en_US")
            if layout not in device.capabilities.text_layouts:
                raise InputEmulationError("Selected input implementation does not support the configured keyboard layout")
            keys = text_keys(text, layout)
            for key in keys:
                device.validate_key(key)
            errors = error_correction if error_correction is not None else settings.get("typing_errors", False)
            pauses = random_pauses if random_pauses is not None else settings.get("typing_random_pauses", True)
            if mode == "exact":
                errors = pauses = False
            if not keys:
                return
            text_layout = windows_keyboard_layout.capture_text_layout(layout)
            self._prepare(device, settings)
            factor = speeds[typing_speed] * device.get_typing_speed_factor()

            def dispatch_text_key(key):
                self._guard_dispatch(before_dispatch)
                windows_keyboard_layout.check_text_layout(layout, text_layout)
                self._check()
                self._observe_dispatch()
                device.key_press_with_delay(key, 100 * factor)

            for key in keys:
                self._check()
                if errors and _should_make_typo():
                    typo = _get_typo_for_char(key)
                    dispatch_text_key(typo)
                    self._wait(random.uniform(0.2, 0.5))
                    dispatch_text_key("\b")
                    self._wait(random.uniform(0.1, 0.2))
                dispatch_text_key(key)
                delay = (_get_typing_speed_for_char(key) if mode == "humanlike" else 0.05) * factor
                if pauses and random.random() < 0.05:
                    delay += random.uniform(0.3, 1.0)
                self._wait(delay)

    def press_key(self, key, delay=100, *, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        delay = nonnegative_seconds(delay, "key delay")
        with self._action("key", input_warning_timer, input_warning_ms) as (device, settings):
            device.validate_key(key)
            self._prepare(device, settings)
            self._guard_dispatch(before_dispatch)
            self._observe_dispatch()
            device.key_press_with_delay(key, delay)

    def press_hotkey(self, modifier, key, *, before_dispatch=None,
                     input_warning_timer=None, input_warning_ms=None):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        modifiers = [modifier] if isinstance(modifier, str) else list(modifier)
        with self._action("hotkey", input_warning_timer, input_warning_ms) as (device, settings):
            for item in (*modifiers, key):
                device.validate_key(item)
            self._prepare(device, settings)
            self._guard_dispatch(before_dispatch)
            self._observe_dispatch()
            return device.send_shortcut(modifiers, key)

    def set_global_typing_speed_factor(self, factor):
        factor = positive_factor(factor)
        with self._lock:
            self._check()
            self._typing_factor_override = factor

    def drag_from_to(self, from_area, to_area, duration=0.5, button="left",
                     pause_before=None, pause_after=None, *, before_dispatch=None, progress=None,
                     input_warning_timer=None, input_warning_ms=None):
        progress = PointerProgress._begin(progress)
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        start = _get_random_point_in_area(parse_area(from_area))
        end = _get_random_point_in_area(parse_area(to_area))
        duration = nonnegative_seconds(duration, "drag duration")
        before = _pointer_pause_s(pause_before, "pause before")
        after = _pointer_pause_s(pause_after, "pause after")
        with self._action("drag", input_warning_timer, input_warning_ms) as (device, settings):
            button = device.capabilities.require_button(button)
            for point in (start, end):
                device.validate_target(*point)
            self._prepare(device, settings)
            self._wait(before)
            progress.phase = "moving"
            self._move_to(device, start, before_dispatch)
            path = device.prepare_drag_path(*end, duration)
            progress.phase = "applying"
            self._guard_dispatch(before_dispatch)
            device.validate_drag_layout(path)
            # The same physical sample must satisfy both the requested grab and the planned origin.
            self._require_cursor_at(device, start, "drag button press", path_start=path.start)
            self._observe_dispatch()
            with self._hold_button(device, button, progress):
                progress.phase = "dragging"
                # Let the target observe the press at the source before the first drag report.
                self._wait(random.uniform(.070, .100))
                with self._safety.pause.cursor_motion():
                    device.replay_drag_path(path)
                # The destination may process the drag a few frames after the cursor arrives.
                self._wait(random.uniform(.350, .500))
            progress.phase = "dropped"
            self._wait(after)
        return start, end

    def scroll(self, amount, direction="down", x=None, y=None, pause_after=0.1,
               *, before_dispatch=None, progress=None, input_warning_timer=None, input_warning_ms=None):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        amount = integer(amount, "scroll amount", minimum=0)
        after = nonnegative_seconds(pause_after, "pause after")
        if (x is None) != (y is None):
            raise ValueError("Both scroll coordinates must be supplied together")
        point = None if x is None else (integer(x, "x coordinate"), integer(y, "y coordinate"))
        with self._action("scroll", input_warning_timer, input_warning_ms) as (device, settings):
            direction = device.capabilities.require_scroll(direction)
            if point is not None:
                device.validate_target(*point)
            if amount == 0:
                return
            progress = PointerProgress._begin(progress)
            self._prepare(device, settings)
            if point is not None:
                progress.phase = "moving"
                self._move_to(device, point, before_dispatch)
            value = 1 if direction in {"up", "right"} else -1
            vertical, horizontal = (value, 0) if direction in {"up", "down"} else (0, value)
            for _ in range(abs(amount)):
                progress.phase = "applying"
                self._guard_dispatch(before_dispatch)
                if point is not None:
                    self._require_cursor_at(device, point, "scroll")
                self._observe_dispatch()
                device.scroll(vertical, horizontal)
                self._wait(0.02)
            self._wait(after)
