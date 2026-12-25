"""The process owner outlives each individual command lease and its transport."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict, dataclass
from threading import Lock
from time import perf_counter_ns
from typing import Protocol
from uuid import uuid4

from runtime.host_capture.protocol import number

from .ledger import Ledger
from .liveness import Watchdog
from .owner import LeaseOwner
from .process_contract import ProcessGrant
from .process_contract import (HEARTBEAT_NS, MAX_AGE_NS, RESOURCE, STOP, ProcessBinding,
                               ProcessCommand, ProcessObservation)
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, outcome, require, window_instance


@dataclass(frozen=True, slots=True)
class Instance:
    """Private to the resource owner. Only its opaque identity is sent to the program."""
    pid: int
    created_at: int

    def __post_init__(self):
        require(number(self.pid, 1, 2**32 - 1) and number(self.created_at, 1), "process.invalid_identity")


class ProcessDevice(Protocol):
    def current(self) -> Instance | None: ...
    def start(self, checkpoint) -> Instance: ...
    def stop(self, expected: Instance, checkpoint) -> None: ...


class ProcessSlot:
    """A fresh owner or a transition through stopped invalidates previous observations."""

    def __init__(self, plan, device: ProcessDevice):
        self.plan, self.device = plan, device
        self.revision = uuid4().hex
        self.instance = self.previous = None

    def read(self):
        current = self.device.current()
        if current != self.instance:
            if self.instance is not None:
                self.previous = self.instance
            self.revision = uuid4().hex
            self.instance = current
        return self.identity(current)

    def identity(self, instance):
        if instance:
            return window_instance(self.plan.node, self.plan.slot, instance.pid, instance.created_at)
        return None


class ProcessOwner(LeaseOwner):
    """One bounded lease. Only the program can ask for the next operation after a confirmed stop."""

    def __init__(self, directory, slot, binding: ProcessBinding, run, *, interlock=None, now=perf_counter_ns):
        require(hex_string(run, 32) and binding.plan == slot.plan, "process.invalid_binding")
        binding.plan.check()
        self.slot, self.binding, self.clock_ns = slot, binding, now
        self.grant = ProcessGrant(run, binding.plan.release, binding.digest, RESOURCE, uuid4().hex,
                           binding.operations, binding.operations, HEARTBEAT_NS, max_age_ns=MAX_AGE_NS)
        self._lane, self._sequence, self._state = Lock(), 0, 0
        self._latest = self._pending = self._expected = None
        self._issued = set()
        self._closed = False
        with ExitStack() as owner:
            self.ledger = None
            if binding.operations:
                def claim(resource):
                    ledger = Ledger(directory, resource)
                    owner.callback(ledger.close)
                    return ledger
                # Do not race an active desktop owner. Past clicks are independent of this request.
                claim(DESKTOP_RESOURCE)
                self.ledger = claim(RESOURCE)
                slot.read()
                if slot.instance:
                    claim(f"window.observe.{slot.instance.pid}")
            # Revoking a grant never means terminating the application.
            self.watch = Watchdog(HEARTBEAT_NS, self._revoke, now=now, interlock=interlock)
            self._resources = owner.pop_all()

    def _revoke(self):
        self._latest = None

    def _check(self):
        self.watch.check()
        require(self.watch.contacted, "execution.control_required")
        self.slot.plan.check()

    def _observe(self):
        self._check()
        current = self.slot.read()
        self._check()
        self._sequence += 1
        self._latest = ProcessObservation(self.grant.identity, self._sequence, self.clock_ns(),
                                          self.slot.revision, current, self.slot.identity(self.slot.previous))
        return asdict(self._latest)

    def _current(self, observation):
        self._check()
        require(self._latest == observation, "process.stale_observation")
        current = self.slot.read()
        require((current, self.slot.revision) == (observation.instance_id, observation.revision),
                "process.instance_changed")
        require(self.clock_ns() >= observation.observed_ns, "execution.invalid_clock")
        self._check()

    def _commands(self, op, fields):
        if op == "process.observe" and not fields:
            return self._observe()
        if op == "submit" and set(fields) == {"intent"} and self.ledger is not None:
            return self._submit(ProcessCommand.read(fields["intent"], self.grant.identity))
        if op == "confirm" and set(fields) == {"id", "after"} and self.ledger is not None:
            return self._confirm(fields["id"], ProcessObservation.read(fields["after"], self.grant.identity))
        raise Refused("process.invalid_operation")

    def _submit(self, command):
        grant, cid = self.grant.identity, command.id
        fingerprint = digest(dict(grant=grant, intent=asdict(command)))
        saved = self.ledger.lookup(grant, cid, fingerprint)
        if saved is not None:
            return saved
        require(command.run == self.grant.run, "execution.run_changed")
        require(self._pending is None, "execution.reconciliation_required")
        require(self._state < len(self.grant.operations) and command.operation == self.grant.operations[self._state],
                "process.operation_denied")
        require(command.step not in self._issued, "execution.step_reused")
        require(len(self._issued) == self._state, "process.operation_exhausted")
        origin = dict(node=self.slot.plan.node, client_id=self.slot.plan.client_id, resource=RESOURCE,
                      run_id=command.run,
                      session_id=self.grant.generation, slot=self.slot.plan.slot,
                      instance_id=command.before.instance_id or command.before.revision,
                      binding=self.grant.binding, release=self.grant.release, step_id=command.step,
                      operation=command.operation, condition_required=True, before=asdict(command.before))
        reserved = outcome(cid, "unknown", "reserved", self._state, "execution.interrupted", release="unknown")
        self.ledger.insert(grant, fingerprint, reserved, origin=origin, settled=False)
        self.watch.reserve(cid)
        self._issued.add(command.step)
        self._pending = command
        dispatched = False

        def checkpoint():
            nonlocal dispatched
            require(not dispatched, "process.already_dispatched")
            self._current(command.before)
            dispatched = True

        try:
            # Even a stale precondition has a durable, settled rejection under its original ID.
            self._current(command.before)
            if command.operation == STOP:
                self.slot.device.stop(self.slot.instance, checkpoint)
                expected = None
            else:
                expected = self.slot.device.start(checkpoint)
                require(isinstance(expected, Instance) and (
                    not self.slot.previous or expected.created_at > self.slot.previous.created_at),
                    "process.wrong_successor")
            require(dispatched, "process.not_dispatched")
            self.slot.read()
            require(self.slot.instance == expected, "process.instance_changed")
            boundary = self.clock_ns()
            require(boundary > command.before.observed_ns, "execution.invalid_boundary")
            self._state += 1
            self._expected = expected, self.slot.revision, boundary
            receipt = outcome(cid, "completed", "returned", self._state, "execution.returned", boundary=boundary)
        except Exception as error:
            code = error.code if isinstance(error, Refused) else "process.device_error"
            if dispatched:
                self.watch.stop("execution.uncertain")
                receipt = outcome(cid, "unknown", "applying", self._state, code)
            else:
                receipt = outcome(cid, "rejected", "admission", self._state, code)
                self._pending = None
        self._latest = None
        self.watch.released(cid, "not_held")
        self.ledger.finish(grant, receipt, settled=self._pending is None)
        return receipt

    def _confirm(self, cid, after):
        require(self._pending and cid == self._pending.id and self._expected, "execution.not_pending")
        expected, revision, boundary = self._expected
        self._pending.check_result(after, boundary)
        self._current(after)
        require((self.slot.instance, self.slot.revision) == (expected, revision), "process.instance_changed")
        self._check()
        identity = (expected.pid, expected.created_at) if expected is not None else None
        self.ledger.confirm(self.grant.identity, cid, proof=asdict(after), local_identity=identity)
        self._latest = self._expected = self._pending = None
        return True

    def close(self):
        self.watch.stop()
        with self._lane, self._resources:
            if not self._closed:
                self._closed = True
                self.watch.close()
                if self._issued:
                    grant = self.grant.identity
                    self.ledger.close_grant(grant, self.watch.report(grant), self._pending.id if self._pending else None)
