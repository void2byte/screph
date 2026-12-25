"""An owner's independent revocation deadline and its observed shutdown, in node time."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from threading import Event, Lock, Thread
from time import perf_counter_ns

from runtime.host_capture.protocol import number, token
from runtime.portable_values import valid_code

from .protocol import Refused, require


@dataclass(frozen=True, slots=True)
class ControlLoss:
    code: str
    observed_ns: int


PAUSE_REASONS = ("window.operator_active", "window.operator_paused", "window.control_pending")


class InterlockedDevice(ABC):
    """An optional local veto. Implementations only read a latch, never poll a driver or wait."""

    @abstractmethod
    def control_loss(self) -> ControlLoss | None:
        """Return the first control loss observed by the adapter for this grant."""


class SupervisedDevice(InterlockedDevice):
    """Bind the device to an independent local witness before issuing a grant."""

    @abstractmethod
    def supervise(self, grant, *, opening_deadline: float | None) -> str | None:
        """Return the one-use journal binding, or None for a device without a release witness."""


@dataclass(frozen=True, slots=True)
class StopReport:
    """Cancellation returning is not evidence that a held control was released."""

    grant: str
    reason: str
    last_contact_ns: int
    deadline_ns: int
    signal_ns: int
    revoked_ns: int
    cancel_started_ns: int
    cancel_finished_ns: int | None
    cancellation: str
    command_id: str | None
    release: str | None
    release_observed_ns: int | None
    clock: str = "node.perf_counter_ns"

    def __post_init__(self):
        times = (self.last_contact_ns, self.deadline_ns, self.signal_ns, self.revoked_ns, self.cancel_started_ns)
        require(self.clock == "node.perf_counter_ns" and token(self.grant) and valid_code(self.reason)
                and all(number(t, 0) for t in times)
                and self.last_contact_ns < self.deadline_ns and self.last_contact_ns <= self.revoked_ns
                and (self.reason != "execution.lease_expired" or self.signal_ns == self.deadline_ns)
                and self.signal_ns <= self.revoked_ns <= self.cancel_started_ns, "execution.invalid_stop_report")
        require((self.cancel_finished_ns is None and self.cancellation == "pending")
                or (number(self.cancel_finished_ns, self.cancel_started_ns) and self.cancellation in ("returned", "failed")),
                "execution.invalid_cancellation")
        require((self.command_id is None and self.release is None and self.release_observed_ns is None)
                or (token(self.command_id) and self.release in ("confirmed", "not_held", "unknown")
                    and ((self.release == "unknown" and self.release_observed_ns is None)
                         or (self.release != "unknown" and number(self.release_observed_ns, 0)))),
                "execution.invalid_release")

    @classmethod
    def read(cls, row, grant):
        try:
            require(isinstance(row, dict) and "clock" in row, "execution.invalid_stop_report")
            report = cls(**row)
        except (TypeError, ValueError):
            raise Refused("execution.invalid_stop_report") from None
        require(report.grant == grant, "execution.grant_changed")
        return report


class Watchdog:
    """STOP never waits for a frame, operation, cleanup or journal transaction."""

    def __init__(self, budget_ns, cancel, *, now=perf_counter_ns, interlock=None, pausable=False):
        self._now, self._budget = now, budget_ns
        self._heartbeat = now()
        self._deadline = self._heartbeat + budget_ns
        self._lock = Lock()
        self.stopped = Event()
        self._reason = ""
        self._cancel = cancel
        self._interlock = interlock
        self._pausable = pausable
        self._may_hold = False
        self._pause = None
        self._signal = self._revoked = self._started = self._finished = None
        self._command = self._release = self._release_time = None
        self._cancellation = "pending"
        self._serial = 0
        self._thread = Thread(target=self._watch, daemon=True, name="execution-lease")
        self._thread.start()

    def _watch(self):
        while not self.stopped.wait(.05):
            with self._lock:
                self._observe()
        with self._lock:
            self._started = self._now()
        result = "failed"
        try:
            self._cancel()
            result = "returned"
        except Exception:
            pass
        finally:
            with self._lock:
                self._finished, self._cancellation = self._now(), result

    def observe(self):
        """Latch a device refusal before returning a failed operation to its caller."""
        with self._lock:
            self._observe()

    def _revoke(self, reason, signal_ns):
        self._reason, self._signal, self._revoked = reason, signal_ns, self._now()
        self.stopped.set()

    def _observe(self):
        if self._reason:
            return
        if self._interlock is not None:
            try:
                loss = self._interlock()
                if loss is not None:
                    require(isinstance(loss, ControlLoss) and valid_code(loss.code)
                            and number(loss.observed_ns, 0, self._now()))
                    # A held control still needs immediate cancellation. Between
                    # calls, takeover pauses input while control and STOP stay live.
                    if self._pausable and loss.code in PAUSE_REASONS and not self._may_hold:
                        self._pause = loss
                    else:
                        self._revoke(loss.code, loss.observed_ns)
                        return
                else:
                    self._pause = None
            except Exception:
                self._revoke("execution.control_unavailable", self._now())
                return
        now = self._now()
        if now >= self._deadline:
            self._revoke("execution.lease_expired", self._deadline)
        return now

    def stop(self, reason="execution.stopped"):
        signal = self._now()
        with self._lock:
            self._observe()
            if not self._reason:
                if reason == "execution.finished" and self._pause:
                    self._revoke(self._pause.code, self._pause.observed_ns)
                else:
                    self._revoke(reason, signal)

    def check(self, pulse=None, *, allow_pause=False):
        with self._lock:
            now = self._observe()
            require(not self._reason, self._reason)
            if pulse is not None:
                require(number(pulse, 1) and pulse == self._serial + 1, "execution.pulse_order")
                self._serial = pulse
                self._heartbeat = now
                self._deadline = self._heartbeat + self._budget
            elif self._pause and not allow_pause:
                raise Refused(self._pause.code)
            return self._pause.code if self._pause else "active"

    @property
    def contacted(self):
        with self._lock:
            return self._serial > 0

    def reserve(self, command_id):
        with self._lock:
            self._command, self._release, self._release_time = command_id, "unknown", None

    def pressing(self):
        """Arm cancellation just before an operation can acquire a button or key."""
        with self._lock:
            self._observe()
            require(not self._reason, self._reason)
            if self._pause:
                raise Refused(self._pause.code)
            self._may_hold = True

    def released(self, command_id, release):
        if release in ("confirmed", "not_held"):
            with self._lock:
                if self._command == command_id:
                    self._may_hold = False
                    self._release, self._release_time = release, self._now()

    def report(self, grant, *, wait=True):
        """Control teardown only. Revocation is already acknowledged on the independent stop request."""
        require(self.stopped.is_set(), "execution.still_active")
        if wait:
            self._thread.join(8)
        with self._lock:
            require(self._started is not None, "execution.cancel_pending")
            return asdict(StopReport(grant, self._reason, self._heartbeat, self._deadline,
                                     self._signal, self._revoked, self._started, self._finished,
                                     self._cancellation, self._command, self._release, self._release_time))

    def close(self):
        self.stop()
        self._thread.join(8)
        require(not self._thread.is_alive(), "execution.cancel_pending")
        require(self._cancellation == "returned", "execution.cancel_failed")
