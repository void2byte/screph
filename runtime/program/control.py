"""Cooperative intervention for one serial program. No transport or device authority."""

from dataclasses import dataclass, replace
from threading import Condition


@dataclass(frozen=True, slots=True)
class ControlState:
    mode: str
    checkpoint: str = ""
    step_id: str = ""
    revision: int = 0
    phase: str = "ready"
    cursor: int = 0
    status: str = ""
    reason: str = ""
    effect_command_id: str = ""
    pending_command_id: str | None = None
    verification_command_id: str | None = None


@dataclass(slots=True)
class _Transition:
    """Updated only by the gate under its condition, with no callbacks into an agent."""

    status: str
    revision: int
    reason: str


class ProgramControl:
    """The host explicitly shares this handle. A history file never grants control."""

    def __init__(self, run_id: str, *, paused: bool = False):
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("program.missing_identity")
        self.run_id = run_id
        self._changed = Condition()
        self._state = ControlState("paused" if paused else "running")
        self._bound = False
        self._operator = None
        self._waiting: _Transition | None = None

    def _bind(self):
        with self._changed:
            if self._bound:
                raise ValueError("program.control_already_bound")
            self._bound = True

    @property
    def state(self) -> ControlState:
        with self._changed:
            return self._state

    def _change(self, **fields):
        self._state = replace(self._state, revision=self._state.revision + 1, **fields)
        self._changed.notify_all()

    def _settle(self, status, reason):
        if self._waiting is not None:
            self._waiting.status = status
            self._waiting.revision = self._state.revision
            self._waiting.reason = reason
            self._waiting = None

    def _transition(self, mode, allowed, expected=None):
        with self._changed:
            if self._state.mode not in allowed or (expected is not None and expected != self._state):
                return False
            self._change(mode=mode)
            self._settle("failed", "superseded")
            return True

    def pause(self):
        with self._changed:
            return not self._state.checkpoint and self._transition("paused", {"running"})

    def advance(self, expected: ControlState):
        # Consume exactly the displayed boundary. Do not accumulate future permissions.
        with self._changed:
            return bool(expected and expected.checkpoint) and self._transition("advance", {"paused"}, expected)

    def resume(self, expected: ControlState):
        return bool(expected and expected.checkpoint) and self._transition("running", {"paused"}, expected)

    def stop(self):
        return self._transition("stopped", {"paused", "advance", "running"})

    def finish(self):
        """Called by the owner after the last step of this session."""
        return self._transition("finished", {"running", "paused", "advance"})

    def _request(self, action, expected):
        """ProgramAccess holds the same condition through authorization and submission."""
        accepted = {"pause": self.pause, "advance": lambda: self.advance(expected),
                    "resume": lambda: self.resume(expected), "stop": self.stop}[action]()
        if not accepted:
            return _Transition("rejected", self._state.revision, "invalid_transition")
        if action == "stop":
            return _Transition("applied", self._state.revision, "admission_closed")
        self._waiting = _Transition("accepted", self._state.revision, "waiting_for_boundary")
        return self._waiting

    def _revoke(self, attachment):
        with self._changed:
            if self._operator == attachment:
                self._operator = None
                # Withdraw an unconsumed pass. Never reopen a closed gate on disconnect.
                if self._waiting is not None and self._state.checkpoint:
                    self._transition("paused", {"advance", "running"})

    def report(self, phase, result, cursor, *, pending, verification):
        with self._changed:
            self._change(step_id=result.step_id, phase=phase, status=result.status, reason=result.reason,
                         cursor=cursor, effect_command_id=result.command_id, pending_command_id=pending,
                         verification_command_id=verification)

    def admit(self, step_id: str, checkpoint: str, *, cursor: int, command_id: str = "") -> bool:
        """Worker only. Once admitted, a boundary cannot be revoked retroactively."""
        with self._changed:
            if self._state.checkpoint:
                raise RuntimeError("program.control_busy")
            paused = self._state.mode == "paused"
            self._change(step_id=step_id, phase=checkpoint, checkpoint=checkpoint if paused else "",
                         cursor=cursor, status="", reason="", effect_command_id=command_id)
            if paused:
                self._settle("applied", "paused_at_boundary")
                self._changed.wait_for(lambda: self._state.mode != "paused")
                mode = self._state.mode
                self._change(mode="paused" if mode == "advance" else mode, checkpoint="")
                self._settle("applied", "boundary_released")
                return mode in {"running", "advance"}
            return self._state.mode == "running"
