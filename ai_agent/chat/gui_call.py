"""One request of a worker to the GUI thread.

Either the GUI thread starts it or the worker withdraws it, never both: a call
which was answered "not executed" cannot start later.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from threading import Event, Lock
import time


class GuiCallOutcome(Enum):
    FINISHED = "finished"
    NOT_STARTED = "not_started"  # and never will
    UNFINISHED = "unfinished"  # the GUI thread still works on it


class GuiCall:
    """``stopped`` is asked in both threads and must only read flags."""

    def __init__(self, stopped: Callable[[], object] | None = None):
        self._stopped = stopped or (lambda: False)
        self._lock = Lock()
        self._started = self._withdrawn = self._unattended = False
        self.done = Event()
        self.result = None
        self.error: Exception | None = None

    def start(self) -> bool:
        """GUI thread, right before the work. False: the call must not run any more."""
        with self._lock:
            if self._withdrawn or self._stopped():
                self._withdrawn = True
                self.done.set()
                return False
            self._started = True
            return True

    def attended(self) -> bool:
        """Whether the worker still waits for the result."""
        with self._lock:
            return not (self._unattended or self._stopped())

    def finish(self) -> bool:
        """GUI thread, after ``result`` or ``error`` is set. False: nobody receives it."""
        with self._lock:
            self.done.set()
            return not self._unattended

    def wait(self, *, start_within: float, finish_within: float,
             leave: Callable[[], object] | None = None) -> GuiCallOutcome:
        """Worker thread. Both limits count from now; a stop ends the wait at once.

        With ``leave`` a stop only keeps the call from starting: the result of a started one is waited
        for until ``leave`` is true.
        """
        leave = leave or self._stopped
        began = time.monotonic()
        while not self.done.wait(.05):
            elapsed = time.monotonic() - began
            with self._lock:
                if not self._started:
                    if elapsed >= min(start_within, finish_within) or self._stopped():
                        self._withdrawn = True
                        return GuiCallOutcome.NOT_STARTED
                elif (elapsed >= finish_within or leave()) and not self.done.is_set():
                    self._unattended = True
                    return GuiCallOutcome.UNFINISHED
        return GuiCallOutcome.NOT_STARTED if self._withdrawn else GuiCallOutcome.FINISHED


__all__ = ["GuiCall", "GuiCallOutcome"]
