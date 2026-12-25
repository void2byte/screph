"""One owner-issued grant for an already bound program. No discovery, transport or device calls."""

from dataclasses import asdict
from uuid import uuid4

from runtime.control import (
    CORE_CONTRACT_VERSION, CapabilityEffect, ControlAck, ControlCapabilityDescriptor,
    ControlCommandEnvelope, RuntimeSessionRef, RuntimeStateSnapshot, RuntimeTargetDescriptor,
    StaleStateRevisionError, validate_command_route,
)
from runtime.portable_values import portable_to_document

from .control import _Transition
from .history import HistoryError, HistoryView
from .session import ProgramSession



class AccessError(RuntimeError):
    """Stable public diagnostic for an unavailable grant or an invalid request."""


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or value != value.strip():
        raise AccessError("program.invalid_request")
    return value


class ProgramAccess:
    """The owner may issue many readers and one revocable controller per serial session."""

    def __init__(self, program: ProgramSession, *, actions: tuple[str, ...] = ()):
        if not isinstance(program, ProgramSession) or program._control is None or program._history is None:
            raise AccessError("program.audited_control_required")
        if (not isinstance(actions, tuple) or any(a not in ("pause", "advance", "resume", "stop") for a in actions)
                or len(set(actions)) != len(actions)):
            raise AccessError("program.invalid_grant")
        self._gate = program._control
        self._binding = program.describe()
        run = _text(self._binding["run_id"])
        self._session = _text(self._binding["session_id"])
        self._view = HistoryView(program._history.path, run_id=run)
        self._attachment = uuid4().hex
        self._target = RuntimeTargetDescriptor(
            "program", run, "runtime.program", "Program", "1",
            tuple(ControlCapabilityDescriptor("program." + action, "1", CapabilityEffect.SIDE_EFFECTING)
                  for action in actions))
        self._receipts = {}
        self._active = True
        with self._gate._changed:
            if actions:
                if self._gate._operator is not None:
                    raise AccessError("program.controller_busy")
                self._gate._operator = self._attachment

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._gate._changed:
            self._active = False
            self._gate._revoke(self._attachment)

    def _check(self):
        if not self._active:
            raise AccessError("program.access_revoked")

    @property
    def actions(self):
        with self._gate._changed:
            self._check()
            return tuple(c.capability_id.removeprefix("program.") for c in self._target.capabilities)

    def _ref(self, revision):
        return RuntimeSessionRef(self._target.target_instance_id, self._attachment, revision, CORE_CONTRACT_VERSION)

    def state(self):
        with self._gate._changed:
            self._check()
            state = self._gate.state
            snapshot = RuntimeStateSnapshot(self._ref(state.revision), self._target.state_schema_version,
                                            {**self._binding, **asdict(state), "actions": self.actions,
                                             "attachment_id": self._attachment})
        return portable_to_document(snapshot.state)

    def _read(self, step_id, after, limit):
        with self._gate._changed:
            self._check()
            state = self._gate.state
        # Readers must never hold the gate during SQLite I/O or wait for the worker.
        if step_id is None:
            page = self._view.events(session_id=self._session, after=after, limit=limit)
        else:
            page = self._view.step(step_id, session_id=self._session, after=after, limit=limit)
        with self._gate._changed:
            self._check()
            if (step_id is None or step_id == state.step_id) and page["head"] < state.cursor:
                raise HistoryError("history.sequence_gap")
            return dict(page, session_id=self._session)

    def events(self, *, after=0, limit=20):
        return self._read(None, after, limit)

    def step(self, step_id, *, after=0, limit=20):
        return self._read(_text(step_id), after, limit)

    def _ack(self, command, transition):
        ack = ControlAck(command.command_id, command.correlation_id, transition.status, transition.revision,
                         {"reason": transition.reason})
        return dict(run_id=self._target.target_instance_id, session_id=self._session,
                    attachment_id=self._attachment, command_id=ack.command_id, correlation_id=ack.correlation_id,
                    action=command.capability_id.removeprefix("program."), status=ack.status.value,
                    resulting_state_revision=ack.resulting_state_revision, reason=ack.diagnostics["reason"])

    def receipt(self, command_id, correlation_id):
        with self._gate._changed:
            self._check()
            entry = self._receipts.get(_text(command_id))
            if entry is None or entry[0].correlation_id != _text(correlation_id):
                raise AccessError("program.receipt_missing")
            return self._ack(*entry)

    def request(self, action, *, run_id, session_id, attachment_id, expected_revision, command_id, correlation_id):
        """Check authority, deduplicate and apply against the same locked revision."""
        with self._gate._changed:
            self._check()
            if (run_id, session_id, attachment_id) != (self._target.target_instance_id, self._session, self._attachment):
                raise AccessError("program.assignment_changed")
            if action not in self.actions or self._gate._operator != self._attachment:
                raise AccessError("program.action_denied")
            if type(expected_revision) is not int or not 0 <= expected_revision < 2**63:
                raise AccessError("program.invalid_request")
            command = ControlCommandEnvelope(_text(command_id), _text(correlation_id), self._ref(expected_revision),
                                             "program." + action, "1", expected_revision)
            entry = self._receipts.get(command_id)
            if entry is not None:
                previous = entry[0]
                if (previous.capability_id != command.capability_id or previous.correlation_id != correlation_id
                        or previous.expected_state_revision != expected_revision):
                    raise AccessError("program.command_conflict")
                return self._ack(*entry)
            state = self._gate.state
            try:
                validate_command_route(self._target, command, actual_state_revision=state.revision)
            except StaleStateRevisionError:
                transition = _Transition("rejected", state.revision, "stale_revision")
            else:
                transition = self._gate._request(action, state)
            self._receipts[command_id] = (command, transition)
            return self._ack(command, transition)
