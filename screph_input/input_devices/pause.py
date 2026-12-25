"""Cooperative operator pause; no device hooks, synthesis or transport I/O."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

from .errors import InputEmulationError, InputTargetChanged


IDLE_POINTER_JITTER_PX = 2


def validate_focus_resume_policy(value):
    if value not in ('auto', 'manual_return'):
        raise ValueError("focus_resume_policy must be 'auto' or 'manual_return'")
    return value


class InputMotionInterrupted(InputEmulationError):
    """Movement stopped; only an unheld move may be replanned by its owner."""


class InputPauseController:
    """Pause state composed into the process-wide input safety owner."""

    QUIET_SECONDS = 5.0
    POLL_SECONDS = 0.05

    def __init__(self, *, clock=time.perf_counter):
        self.requested = threading.Event()
        self._lock = threading.Lock()
        self._clock = clock
        self._manual = False
        self._target_ready = True
        self._reason = ""
        self._activity = None
        self._quiet_since = None
        self.cursor_takeover_enabled = False
        self.focus_loss_enabled = False
        self._cursor_anchor = None
        self._motion_depth = 0
        self._settle_until = None
        self._settle_position = None
        self._stable_since = None
        self.takeover_count = 0
        self._last_request = None
        self.resume_target = None
        self.focus_sequence = None
        self._switching_foreground = 0
        self._focus_target = None
        self._focus_policy = 'auto'
        self._unobserved_target_change = False

    @property
    def last_request(self):
        """One immutable observation for owners whose grant cannot survive a pause, even after reset."""
        return self._last_request

    def _signal_request(self):
        # Published under the existing controller lock. No callbacks or driver work on this path.
        if not self.requested.is_set():
            self._last_request = (time.perf_counter_ns(), self._reason)
        self.requested.set()

    @contextmanager
    def switching_foreground(self):
        """A focus owner's unheld shell interaction may resume at a new foreground after quiet."""
        with self._lock:
            self._switching_foreground += 1
        try:
            yield
        finally:
            with self._lock:
                self._switching_foreground -= 1

    def set_focus_sequence(self, callback, *, target=None):
        """Register an observed focus sequence using the current owner's pointer."""
        if callback is not None and not callable(callback):
            raise TypeError('Focus sequence must be callable')
        if target is not None and (callback is None or not isinstance(target, tuple)
                                   or len(target) != 3 or any(type(i) is not int or i <= 0 for i in target)):
            raise ValueError('A bound resume target must identify its native window, process and thread')
        with self._lock:
            if self._focus_target is not None and callback is None:
                self.resume_target = None
            self.focus_sequence = callback
            self._focus_target = target
            if target is not None:
                self.resume_target = target

    def begin_focus_sequence(self):
        """Claim only a current target-wait pause; never clear a concurrent manual pause."""
        with self._lock:
            if (self._manual or self._focus_policy != 'auto' or self._target_ready
                    or not self.requested.is_set() or self.focus_sequence is None):
                return None
            result = self.focus_sequence, self.resume_target, self.focus_loss_enabled
            self.focus_loss_enabled = False
            self._reason = ''
            self._target_ready = True
            self._activity = self._quiet_since = None
            self.requested.clear()
            return result

    def end_focus_sequence(self, previous, target_ready):
        with self._lock:
            self.focus_loss_enabled = previous
            if not target_ready and not self.requested.is_set():
                self._reason = 'focus_lost'
                self._target_ready = False
                self._activity = self._quiet_since = None
                self._signal_request()

    def set_resume_target(self, target, *, policy='auto'):
        """The process input queue shares the most recently admitted target."""
        with self._lock:
            self._focus_policy = validate_focus_resume_policy(policy)
            if self._focus_target is not None:
                self.resume_target = self._focus_target
                return
            if self.resume_target is None or not self.requested.is_set():
                self.resume_target = target

    def require_current_target(self):
        with self._lock:
            if self._unobserved_target_change:
                self._unobserved_target_change = False
                raise InputTargetChanged('Foreground changed during operator control; observe a fresh target before input')

    def enable_cursor_takeover(self, enabled=True, *, pause_on_focus_loss=False):
        """Explicit session opt-in; the existing input owner supplies samples."""
        if type(enabled) is not bool or type(pause_on_focus_loss) is not bool:
            raise TypeError("Takeover options must be bool")
        with self._lock:
            self.focus_loss_enabled = enabled and pause_on_focus_loss
            if self.cursor_takeover_enabled == enabled:
                return
            self.cursor_takeover_enabled = enabled
            self._cursor_anchor = None
            self._settle_until = None

    @contextmanager
    def cursor_motion(self):
        """Exclude all owned movement, including delivery/arrival observation.

        Scopes nest because actions and transport-independent motion share this
        owner. ACK alone never ends the exclusion: idle samples must also settle.
        """
        with self._lock:
            self._motion_depth += 1
            self._cursor_anchor = None
        try:
            yield
        finally:
            with self._lock:
                self._motion_depth -= 1
                if not self._motion_depth:
                    from .protocol import MOVE_SETTLE_TIMEOUT_SECONDS
                    self._settle_until = self._clock() + MOVE_SETTLE_TIMEOUT_SECONDS
                    self._settle_position = self._stable_since = None

    def observe_cursor(self, position):
        """Detect displacement from a fixed idle anchor, never total path length.

        Two-pixel jitter does not accumulate. Small deliberate steps eventually
        leave the anchor's tolerance and are detected. No source is inferred
        during an owned motion or its delivery/settle interval.
        """
        from .protocol import CURSOR_STABLE_SECONDS
        with self._lock:
            if not self.cursor_takeover_enabled or self._motion_depth:
                return
            position = tuple(position)
            now = self._clock()
            if self.requested.is_set():
                if (self._cursor_anchor is None or
                        max(abs(a - b) for a, b in zip(position, self._cursor_anchor)) > IDLE_POINTER_JITTER_PX):
                    self._cursor_anchor = position
                    self._quiet_since = None
                return
            if self._settle_until is not None:
                if position != self._settle_position:
                    self._settle_position, self._stable_since = position, now
                if now < self._settle_until or now - self._stable_since < CURSOR_STABLE_SECONDS:
                    return
                self._settle_until = None
                self._cursor_anchor = position
                return
            if self._cursor_anchor is None:
                self._cursor_anchor = position
            elif max(abs(a - b) for a, b in zip(position, self._cursor_anchor)) > IDLE_POINTER_JITTER_PX:
                self.takeover_count += 1
                self._reason = "user_takeover"
                self._target_ready = True
                self._activity = self._quiet_since = None
                self._cursor_anchor = position
                self._signal_request()

    def request(self, reason):
        with self._lock:
            self._reason = reason
            self._target_ready = True
            self._activity = self._quiet_since = None
            self._signal_request()

    def toggle_manual(self):
        with self._lock:
            self._manual = not self._manual
            self._reason = "operator_hotkey"
            self._target_ready = True
            self._activity = self._quiet_since = None
            self._signal_request()

    def reset(self):
        with self._lock:
            self._unobserved_target_change = False
            self._manual = False
            self._reason = ""
            self._target_ready = True
            self._activity = self._quiet_since = None
            self.requested.clear()

    def observe(self, activity, *, mouse_held=False, target_ready=True):
        """Called only while paused; activity is an opaque OS input timestamp."""
        with self._lock:
            if not self.requested.is_set():
                return
            if self._switching_foreground and self._focus_policy == 'auto' and not self._manual:
                # The previous application can disappear or stay in the background
                # while the owner chooses a target. Manual pause and held controls
                # still reset the normal quiet countdown below.
                target_ready = True
            now = self._clock()
            was_target_ready = self._target_ready
            self._target_ready = target_ready
            reassess = (not target_ready and self._focus_policy == 'auto'
                        and self.focus_sequence is None and not self._manual)
            if (self._activity != activity or mouse_held or self._manual or
                    (not reassess and (not target_ready or not was_target_ready))):
                self._activity = activity
                self._quiet_since = now
            elif self._quiet_since is None:
                self._quiet_since = now
            elif now - self._quiet_since >= self.QUIET_SECONDS:
                self._unobserved_target_change = reassess
                if reassess:
                    self.resume_target = None
                self.requested.clear()

    def status(self):
        with self._lock:
            if not self.requested.is_set():
                return {"phase": "running", "remaining_ms": 0, "reason": ""}
            remaining = self.QUIET_SECONDS if self._quiet_since is None else max(
                0.0, self.QUIET_SECONDS - (self._clock() - self._quiet_since))
            phase = 'resume_wait'
            if self._manual:
                phase = 'manual_pause'
            elif not self._target_ready:
                if self._focus_policy == 'manual_return':
                    phase = 'waiting_target'
                elif self.focus_sequence is not None:
                    phase = 'restoring_focus'
            return {"phase": phase,
                    "remaining_ms": int(remaining * 1000), "reason": self._reason}


class PauseChordDetector:
    """Ctrl+Alt+S+T edges from one keyboard; no ordinary typed text retained."""

    def __init__(self, toggle):
        self._toggle = toggle
        self._held = {}
        self._fired = set()

    def remove_device(self, device):
        self._held.pop(device, None)
        self._fired.discard(device)

    def feed(self, key, down, *, device):
        if not device or key not in {"s", "t", "control_left", "control_right",
                                    "alt_left", "alt_right"}:
            return
        held = self._held.setdefault(device, set())
        if down:
            held.add(key)
        else:
            held.discard(key)
        complete = (bool(held & {"control_left", "control_right"}) and
                    bool(held & {"alt_left", "alt_right"}) and {"s", "t"} <= held)
        if complete and device not in self._fired:
            self._fired.add(device)
            self._toggle()
        # Release both letter keys before accepting another chord. Releasing
        # just a modifier and keyboard repeat cannot toggle it back on.
        if not held & {"s", "t"}:
            self._fired.discard(device)
        if not held:
            self._held.pop(device, None)
