"""Bounded observation after a run releases its resources. No grant, restart or action channel."""

from __future__ import annotations

from dataclasses import dataclass
import math
from time import monotonic, sleep
from typing import Callable, Literal

from runtime.portable_values import valid_code


@dataclass(frozen=True, slots=True)
class Readiness:
    status: Literal["waiting", "ready", "unavailable"]
    code: str

    def __post_init__(self):
        if self.status not in ("waiting", "ready", "unavailable") or not valid_code(self.code):
            raise ValueError("readiness.invalid_observation")


class _End(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


class WaitBudget:
    """One clock for the whole wait. Local probes must cooperate or use an owned process."""

    def __init__(self, deadline, stopped, draining):
        self._deadline = deadline
        self._stopped, self._draining = stopped, draining
        self.cleanup_complete = True

    def remaining(self):
        if self._stopped():
            raise _End("stopped", "execution.stopped")
        left = self._deadline - monotonic()
        if left <= 0:
            raise _End("timed_out", "readiness.deadline")
        return left

    def read_process(self, spec):
        """For blocking reads only. The application supplies a fixed local ProcessLaunchSpec."""
        from runtime.process_host import ControlledProcessHost, ProcessProtocolMode, ProcessTerminalState

        self.remaining()
        if spec.protocol_mode != ProcessProtocolMode.RAW or spec.timeout_seconds is None:
            raise ValueError("readiness.invalid_probe")
        session = ControlledProcessHost().start(spec)
        self.cleanup_complete = False
        receipt = None
        try:
            while receipt is None:
                try:
                    receipt = session.wait(timeout=min(.1, self.remaining()))
                except TimeoutError:
                    continue
        finally:
            if receipt is None:
                session.request_stop("readiness ended")
                receipt = session.wait()
            # Retain authority over exactly this process tree until it and its streams drain.
            if receipt.process_tree_cleanup_error:
                try:
                    self._draining()
                finally:
                    receipt = session.retry_cleanup(timeout=1)
                    while receipt.process_tree_cleanup in ("job_cleanup_pending", "job_cleanup_failed"):
                        sleep(.1)
                        receipt = session.retry_cleanup(timeout=1)
                    if receipt.process_tree_cleanup_error:
                        raise _End("failed", "readiness.cleanup_unconfirmed")
            self.cleanup_complete = True
        self.remaining()
        if (receipt.state != ProcessTerminalState.COMPLETED or receipt.exit_code != 0
                or receipt.stop_requested or receipt.stdout_truncated
                or receipt.subject_digest != spec.subject.digest or receipt.launch_id != spec.launch_id):
            raise _End("failed", "readiness.probe_failed")
        return receipt.stdout_tail


@dataclass(frozen=True, slots=True)
class ReadinessWait:
    timeout_s: float
    interval_s: float
    probe: Callable[[WaitBudget], Readiness]

    def __post_init__(self):
        if not callable(self.probe) or not all(
                type(n) in (float, int) and math.isfinite(n) and n > 0 for n in (self.timeout_s, self.interval_s)):
            raise ValueError("readiness.invalid_policy")

    def observe(self, *, stopped, publish):
        start = monotonic()
        attempts = 0

        def record(status, code):
            return dict(status=status, code=code, attempts=attempts, limit_s=self.timeout_s,
                        elapsed_s=round(monotonic() - start, 3),
                        cleanup_complete=budget.cleanup_complete and status != "checking")

        def draining():
            publish(record("draining", "readiness.cleanup_pending"))

        budget = WaitBudget(start + self.timeout_s, stopped, draining)
        try:
            while True:
                budget.remaining()
                attempts += 1
                publish(record("checking", "readiness.checking"))
                budget.remaining()
                result = self.probe(budget)
                budget.remaining()
                if not isinstance(result, Readiness):
                    raise ValueError("readiness.invalid_observation")
                if result.status != "waiting":
                    return record(result.status, result.code)
                after = monotonic() + self.interval_s
                publish(record("waiting", result.code))
                while True:
                    left = budget.remaining()
                    delay = after - monotonic()
                    if delay <= 0:
                        break
                    sleep(min(.1, delay, left))
        except _End as end:
            return record(end.status, end.code)
        except Exception:
            if stopped():
                return record("stopped", "execution.stopped")
            return record("failed", "readiness.probe_failed")
