"""One change of the program at a time, in the order in which external agents asked for it.

The application broker and the server of every task use the same queue. Only
their worker threads wait in it, never the GUI thread.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from threading import Condition, Event
import time

from ai_agent.chat.gui_call import GuiCall, GuiCallOutcome
from . import refusals

# Nobody waits for the answer of a call any more, so nobody waits for its end either.
_NOT_AWAITED = ("agent.control.closed", "agent.control.cancelled")
# A client gives up after 35 seconds (tool_timeout_sec of a lease): all three
# together, and the step which finds the task of a call, stay below that.
QUEUE_SECONDS = 5.0  # a change waits for its turn
START_SECONDS = 2.0  # the GUI thread takes a call
FINISH_SECONDS = 25.0  # the GUI thread has taken the call and finished it


class ChangeTurn:
    def __init__(self, operation: str, client: str):
        self.operation, self.client = operation, client
        self.started_at = ""
        self._left = False
        self._until: Event | None = None

    def hold_until(self, finished: Event | None) -> None:
        """The change outlives its call: the next one waits for ``finished`` as well."""
        self._until = finished

    def _over(self) -> bool:
        return self._left and (self._until is None or self._until.is_set())


class ChangeQueue:
    def __init__(self):
        self._state = Condition()
        self._turns: deque[ChangeTurn] = deque()

    @contextmanager
    def turn(self, operation: str, client: str, stopped: Callable[[], str]):
        """Wait for the turn and hold it. ``stopped`` returns the refusal code of a call that must not start."""
        turn = ChangeTurn(operation, client)
        with self._state:
            self._turns.append(turn)
            self._wait(turn, stopped)
        try:
            yield turn
        finally:
            with self._state:
                turn._left = True
                self._state.notify_all()

    def running(self) -> dict:
        """The change in progress as ``{operation, agent, started_at}``, or an empty dict."""
        with self._state:
            first = self._first()
            return {} if first is None else {
                "operation": first.operation, "agent": first.client, "started_at": first.started_at}

    def _first(self) -> ChangeTurn | None:
        while self._turns and self._turns[0]._over():
            self._turns.popleft()
        first = self._turns[0] if self._turns else None
        if first is not None and not first.started_at:
            first.started_at = refusals.now()
        return first

    def _wait(self, turn: ChangeTurn, stopped: Callable[[], str]) -> None:
        deadline = time.monotonic() + QUEUE_SECONDS
        while True:
            first, code = self._first(), stopped()
            if first is turn and not code:
                return
            if code or time.monotonic() >= deadline:
                self._turns.remove(turn)
                self._state.notify_all()
                raise refusals.ControlRefusal(code) if code else refusals.ControlRefusal(
                    "agent.control.busy", **refusals.busy(first.operation, first.client, first.started_at))
            self._state.wait(.05)


CHANGES = ChangeQueue()


def finish_on_gui(call: GuiCall, stopped: Callable[[], str], turn: ChangeTurn | None = None, *,
                  finish_within: float | None = None) -> None:
    """Wait for a call which the GUI thread received; the refusal tells whether it started.

    A call which has started finishes and answers even when the person closes the access meanwhile.
    """
    outcome = call.wait(start_within=START_SECONDS,
                        finish_within=FINISH_SECONDS if finish_within is None else finish_within,
                        leave=lambda: stopped() in _NOT_AWAITED)
    if outcome is GuiCallOutcome.NOT_STARTED:
        raise refusals.ControlRefusal(stopped() or "agent.control.ui_busy")
    if outcome is GuiCallOutcome.UNFINISHED:
        if turn is not None:
            turn.hold_until(call.done)
        raise refusals.ControlRefusal("agent.control.dispatch_timeout")


__all__ = ["CHANGES", "ChangeQueue", "ChangeTurn", "FINISH_SECONDS", "QUEUE_SECONDS", "START_SECONDS",
           "finish_on_gui"]
