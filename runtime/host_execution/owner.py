"""Admission and reconciliation beside a resource. No application, GUI or transport policy."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import ExitStack
from dataclasses import asdict
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Callable, Protocol
from uuid import uuid4

from runtime.host_capture.protocol import number, parse, token

from .ledger import Ledger
from .liveness import InterlockedDevice, SupervisedDevice, Watchdog
from .protocol import Grant, Interrupted, Refused, digest, outcome, require, respond


if TYPE_CHECKING:
    from runtime.host_capture.publisher import FramePublisher


class Device(Protocol):
    """Only this owner knows the operations and the local conditions of a physical effect."""

    resource: str
    operations: tuple[str, ...]

    def validate(self, operation, arguments, binding) -> None: ...
    def perform(self, operation, arguments, binding, checkpoint: Callable[[str], None]) -> str: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...


class DevicePort(ABC):
    """An owner can attest a physical return without any application predicate."""

    @property
    @abstractmethod
    def direct(self) -> bool:
        """Only available for an explicitly bound resource."""

    def resume(self):
        """Recheck a paused resource, without moving or pressing anything."""

    @abstractmethod
    def metadata(self, binding, operation):
        """Return a snapshot restricted to the exact resource."""


class ConditionDevice(ABC):
    """The owner can also establish the postcondition of selected granted operations.

    The caller may ask for a boolean for the latest frame, never a selector or
    an arbitrary state field. The operation must still validate at dispatch.
    """

    @property
    @abstractmethod
    def conditions(self) -> tuple[str, ...]:
        """Operations with a required condition, a subset of the device's operations."""

    @abstractmethod
    def condition(self, operation: str, binding) -> bool:
        """Read the current state without changing the resource."""


class SessionWitness(ABC):
    """The owner can recheck one assigned surface for the last frame, without any input capability."""

    @abstractmethod
    def verify_surface(self) -> int:
        """Check the surface and return the remaining local approval interval in nanoseconds."""


class LeaseOwner:
    """One grant with serial effects, independent STOP and receipt lookup on the control lane."""

    def exchange(self, lane, body):
        return respond(body, lambda op, fields: self._route(lane, op, fields))

    def open_grant(self, fields):
        require(fields == dict(run=self.grant.run, release=self.grant.release, binding=self.binding.digest),
                "execution.binding")
        self.watch.check()
        return asdict(self.grant)

    def _route(self, lane, op, fields):
        if op == "open" and lane == "commands":
            return self.open_grant(fields)
        require(fields.pop("grant", None) == self.grant.identity, "execution.grant_changed")
        if op == "end" and not fields and lane in ("control", "commands"):
            self.watch.stop()
            if lane == "control":
                return dict(ended=True, stop=self.watch.report(self.grant.identity))
            return "ended"
        if lane == "control":
            if op == "stop" and set(fields) == {"cause"}:
                causes = {"requested": "execution.stopped", "finished": "execution.finished",
                          "control_lost": "execution.disconnected"}
                require(isinstance(fields["cause"], str) and fields["cause"] in causes)
                self.watch.stop(causes[fields["cause"]])
                return "revoked"
            if op == "pulse" and set(fields) == {"serial"} and number(fields["serial"], 1):
                return self.watch.check(fields["serial"])
            if op == "status" and self.ledger is not None and set(fields) == {"id"} and token(fields["id"]):
                return self.ledger.lookup(self.grant.identity, fields["id"]) or outcome(
                    fields["id"], "unknown", "not_found", self._state, "execution.not_found", release="unknown")
            if op == "clock" and not fields:
                return self.clock_ns()
            raise Refused("execution.control_only")
        require(lane == "commands" and self._lane.acquire(blocking=False), "execution.busy")
        try:
            return self._commands(op, fields)
        finally:
            self._lane.release()

    def _commands(self, op, fields):
        raise NotImplementedError


class ExecutionNode(LeaseOwner):
    """One generation. Effects are serial. Frames, STOP and status do not wait for them."""

    def open_grant(self, fields):
        receipt = super().open_grant(fields)
        warning = getattr(self.device, "input_warning_ms", None)
        if warning is not None:
            receipt["input_warning_ms"] = warning
        return receipt

    def __init__(self, directory, *, resource: str, open_pair: Callable[[ExitStack], tuple[FramePublisher, Device]],
                 run, release, clock_ns, heartbeat_ns=10_000_000_000,
                 instance_id=None, admission=None, opening_deadline=None):
        """Reserve the locally assigned resource before opening a source or preparing a device."""
        require(token(resource) and token(run) and token(release))
        self.clock_ns = clock_ns
        self._lane = Lock()
        self._capture_lane = Lock()
        self._state = 0
        self._completed_at_ns = None
        self._issued_steps = set()
        self._latest = None
        self._pending = self._pending_operation = None
        self._checked = None
        self._settled = None
        self._closed = False
        self.watch = None
        self._admission = admission
        with ExitStack() as owner:
            if admission:
                admission.reserve(owner)
            try:
                self.ledger = Ledger(directory, resource, pending_exit=admission.pending_exit if admission else None)
            except Refused as exc:
                if admission and exc.code == "execution.resource_busy":
                    admission.busy()
                raise
            owner.callback(self.ledger.close)
            owner.push(self._closed_owner)
            self._boundary = admission.required_boundary(self.ledger) if admission else None
            self._rechecked_ns = None
            require(opening_deadline is None or monotonic() < opening_deadline, "execution.open_deadline")
            self.publisher, self.device = open_pair(owner)
            owner.callback(self._release_source)
            owner.callback(self.device.close)
            require(self.device.resource == resource, "execution.resource_changed")
            self.binding = self.publisher.binding
            # Without a cross-session identity only evidence from this binding is attributable.
            self.instance_id = self.binding.digest if instance_id is None else instance_id
            require(token(self.instance_id), "execution.invalid_instance")
            conditions = self.device.conditions if isinstance(self.device, ConditionDevice) else ()
            self.grant = Grant(run, release, self.binding.digest, resource, uuid4().hex,
                               self.device.operations, conditions, heartbeat_ns)
            self._exit = admission.pending_exit if admission else None
            if self._exit:
                require((release, self.instance_id, self.grant.operations) ==
                        (self._exit.release, self._exit.instance_id, self._exit.operations), "session.invalid_exit")
            self._release_guard = None
            if isinstance(self.device, SupervisedDevice) and self.device.operations:
                self._release_guard = self.device.supervise(self.grant, opening_deadline=opening_deadline)
            require(opening_deadline is None or monotonic() < opening_deadline, "execution.open_deadline")
            if admission:
                admission.started(self.grant.identity)
            interlock = self.device.control_loss if isinstance(self.device, InterlockedDevice) else None
            self._direct = isinstance(self.device, DevicePort) and self.device.direct
            self._issued_frames = set()
            self.watch = Watchdog(heartbeat_ns, self.device.cancel, interlock=interlock, pausable=self._direct)
            owner.callback(self.watch.close)
            self._resources = owner.pop_all()

    def capture(self, body):
        """Register only intact observations issued by this publisher, never claims from a caller.

        A read is also served while a command moves the pointer or holds a button. The pointer can
        then hover over, cover or change interface elements, so such a frame may be unfit for a decision.
        """
        require(self._capture_lane.acquire(blocking=False), "execution.busy")
        try:
            # A direct read never takes the command lane, so neither side waits for or refuses the other.
            direct_read = self._direct and parse(body)[0].get("op") == "read"
            exclusive = not direct_read and self._lane.acquire(blocking=False)
            try:
                return self._capture(body, during_command=not exclusive)
            finally:
                if exclusive:
                    self._lane.release()
        finally:
            self._capture_lane.release()

    def _capture(self, body, *, during_command):
        # A plan ties its command and confirmation to the latest frame. A frame read during
        # the command is only an observation: it replaces neither and cannot confirm the effect.
        register = self._direct or not during_command
        if register:
            self._latest = self._checked = None
        boundary = None if self._direct else self._completed_at_ns
        # The application asks for a frame of now. Skip the ones queued since its previous read on this side of the link.
        answer = self.publisher.exchange(body, after_ns=boundary, stopped=self.watch.stopped, reads_only=during_command,
                                         prefer_after_ns=self.clock_ns() if self._direct else None)
        row, _ = parse(answer)
        if row["result"] == "frame" and row["gap_count"] == 0 and register:
            b = self.binding
            self._latest = dict(frame=b.generation + "." + row["frame_id"], sequence=row["sequence"],
                                timestamp=row["captured_at_ns"], geometry=b.geometry,
                                source=b.spec().source_id, session=b.session_id, xxh3_128=row["xxh3_128"],
                                state=None if self._direct else self._state)
            if self._direct and self.grant.operations:
                # Only a fingerprint of a packet actually issued by this owner. Neither
                # a subsequent observation nor another operation spends a frame.
                self._issued_frames.add(bytes.fromhex(digest(self._latest)))
        elif row["result"] == "error" and row["reason"] not in (
                "capture.not_read", "capture.reader_busy", "capture.no_frame"):
            self.watch.stop("execution.source_failed")
        return answer

    def _commands(self, op, fields):
        if op == "window.resume" and not fields:
            require(self._direct and self.watch.contacted and self.grant.operations, "window.input_required")
            self.watch.check(allow_pause=True)
            self.device.resume()
            return self.watch.check(allow_pause=True)
        if op in ("window.info", "window.pointer", "window.layout") and not fields:
            require(isinstance(self.device, DevicePort) and self.device.direct and self.watch.contacted,
                    "window.metadata_denied")
            self.watch.check()
            data = self.device.metadata(self.binding, op)
            self.watch.check()
            return data
        if op == "overlay.draw" and set(fields) == {"events"}:
            # Display only: no input device, no input checks, no journal. Also on an observe lease.
            require(isinstance(self.device, DevicePort) and self.device.direct and self.watch.contacted,
                    "window.metadata_denied")
            self.watch.check(allow_pause=True)
            return self.device.overlay(fields["events"])
        if op == "library.read" and set(fields) == {"function", "args"}:
            # Read-only, also on an observe lease. Never opens the input device.
            require(isinstance(self.device, DevicePort) and self.device.direct and self.watch.contacted,
                    "window.metadata_denied")
            self.watch.check()
            data = self.device.read(self.binding, fields["function"], fields["args"])
            self.watch.check()
            return data
        if op == "milestone.recheck" and set(fields) == {"frame", "boundary"}:
            require(self._boundary and fields["boundary"] == self._boundary and self.watch.contacted
                    and self._pending is None and not self._issued_steps, "resume.recheck_denied")
            self.watch.check()
            self._current(fields["frame"])
            self._rechecked_ns = self._latest["timestamp"]
            self._latest = self._boundary = None
            return True
        if op == "window.attest" and set(fields) == {"frame"}:
            require(not self.grant.operations and isinstance(self.device, SessionWitness)
                    and self.watch.contacted, "session.attestation_denied")
            self.watch.check()
            self._current(fields["frame"])
            remaining = self.device.verify_surface()
            self.watch.check()
            self._current(fields["frame"])
            checked = self.clock_ns()
            require(number(remaining, 1), "session.invalid_attestation")
            return dict(grant=self.grant.identity, instance_id=self.instance_id, frame=self._latest,
                        checked_at_ns=checked, valid_for_ns=remaining)
        if op == "confirm.exit" and set(fields) == {"id", "request_id", "timeout_ms"}:
            require(self._exit and self._pending and fields["id"] == self._pending
                    and self._exit.request.command_id == fields["request_id"]
                    and number(fields["timeout_ms"], 1, 30_000), "session.invalid_exit")
            return self._confirm_exit(fields["timeout_ms"])
        if op == "confirm" and set(fields) == {"id", "frame"}:
            require(not self._exit, "session.exit_proof_required")
            return self._confirm(fields["id"], fields["frame"])
        if op == "condition" and set(fields) == {"operation", "frame"}:
            operation = fields["operation"]
            require(self._checked is None, "execution.condition_already_read")
            require(not self._pending or operation == self._pending_operation, "execution.condition_denied")
            value = self._condition(operation, fields["frame"])
            self._checked = (operation, value)
            return value
        if op == "submit" and set(fields) == {"intent"}:
            require(not self._boundary, "resume.recheck_required")
            return self._submit(fields["intent"])
        raise Refused("execution.invalid_operation")

    def _current(self, frame):
        if self._direct and self.grant.operations:
            require(bytes.fromhex(digest(frame)) in self._issued_frames, "execution.frame_changed")
        else:
            require(self._latest is not None and digest(frame) == digest(self._latest), "execution.frame_changed")
        require(frame["timestamp"] <= self.clock_ns(), "execution.invalid_clock")

    def _condition(self, operation, frame):
        require(operation in self.grant.conditions, "execution.condition_denied")
        self.watch.check()
        self._current(frame)
        try:
            value = self.device.condition(operation, self.binding)
        finally:
            self.watch.observe()
        self.watch.check()
        self._current(frame)
        require(type(value) is bool, "execution.invalid_condition")
        return value

    def _confirm_exit(self, timeout_ms):
        cid = self._pending
        receipt = self.ledger.lookup(self.grant.identity, cid)
        require(receipt["status"] == "completed" and receipt["evidence"]["release"] == "confirmed"
                and receipt["evidence"]["boundary_ns"] == self._completed_at_ns, "execution.not_completed")
        proof = self._admission.observe_exit(self.grant.identity, cid, self._completed_at_ns, timeout_ms,
                                             self.clock_ns, self.watch.check)
        self.watch.check()
        self.ledger.confirm(self.grant.identity, cid, proof=dict(process_exit=proof))
        self._pending, self._pending_operation, self._settled = None, None, cid
        self._latest = None
        return proof

    def _confirm(self, command_id, frame):
        if self._settled == command_id and self._settled is not None:
            return True
        require(command_id == self._pending and command_id is not None, "execution.not_pending")
        receipt = self.ledger.lookup(self.grant.identity, command_id)
        require(receipt["status"] == "completed", "execution.not_completed")
        self._current(frame)
        require(frame["timestamp"] > receipt["evidence"]["boundary_ns"], "execution.before_completion")
        if self._pending_operation in self.grant.conditions:
            require(self._checked == (self._pending_operation, True), "execution.condition_unconfirmed")
            try:
                require(self._condition(self._pending_operation, frame), "execution.condition_unconfirmed")
            finally:
                # A changed or unavailable state also consumes the proof. Recheck only on a new frame.
                self._latest = self._checked = None
        self.watch.check()
        proof = dict(frame=frame["frame"], timestamp=frame["timestamp"]) if self._admission else None
        self.ledger.confirm(self.grant.identity, command_id, proof=proof)
        self._pending, self._pending_operation, self._settled = None, None, command_id
        self._latest = None  # The proof cannot double as the next decision frame.
        return True

    def _submit(self, data):
        require(isinstance(data, dict) and set(data) == {
            "id", "run", "step", "frame", "operation", "arguments", "reason"})
        cid, grant = data["id"], self.grant
        require(token(cid) and token(data["step"]) and token(data["run"]))
        fingerprint = digest(dict(grant=grant.identity, intent=data))
        previous = self.ledger.lookup(grant.identity, cid, fingerprint)
        if previous is not None:
            return previous
        phase = "admission"

        def guard():
            self.watch.check()
            self._current(data["frame"])

        def checkpoint(name):
            nonlocal phase
            require(name in ("moving", "applying"), "execution.invalid_phase")
            guard()
            if phase != name:
                progress = outcome(cid, "unknown", name, self._state, "execution.interrupted", release="unknown")
                self.ledger.finish(grant.identity, progress)
                guard()
                if direct and name == "applying":
                    from .window_actions import CLICKS, DRAG, KEYBOARD
                    if data["operation"] in (*CLICKS, DRAG, *KEYBOARD):
                        self.watch.pressing()
                phase = name

        origin = dict(node=self.binding.node, resource=grant.resource, run_id=grant.run,
                      session_id=self.binding.session_id, slot=self.binding.slot, instance_id=self.instance_id,
                      binding=grant.binding, release=grant.release, clock=self.binding.clock,
                      timestamp_origin=self.binding.timestamp_origin, step_id=data["step"],
                      condition_required=not self._direct and data["operation"] in grant.conditions,
                      operation=data["operation"] if token(data["operation"]) else "invalid")
        try:
            require(data["run"] == grant.run, "execution.run_changed")
            require(self._pending is None, "execution.reconciliation_required")
            require(data["step"] not in self._issued_steps, "execution.step_reused")
            require(data["operation"] in grant.operations, "execution.unsupported")
            if self._exit:
                require(not self._issued_steps, "window.operation_limit")
                self._exit.check_arguments(data["arguments"])
            if not self._direct and data["operation"] in grant.conditions:
                require(self._checked == (data["operation"], False), "execution.condition_required")
            guard()
            require(self._rechecked_ns is None or self._latest["timestamp"] > self._rechecked_ns,
                    "resume.recheck_frame")
            self.device.validate(data["operation"], data["arguments"], self.binding)
        except Refused as exc:
            self.watch.observe()
            if self._pending is None:
                self._latest = None
            receipt = outcome(cid, "rejected", phase, self._state, exc.code)
            self.ledger.insert(grant.identity, fingerprint, receipt, settled=True, origin=origin)
            return receipt

        # A crash at any later instruction leaves an unresolved operation, even across a reboot.
        reserved = outcome(cid, "unknown", "reserved", self._state, "execution.interrupted", release="unknown")
        origin["frame_id"] = data["frame"]["frame"]
        if self._release_guard:
            origin["release_guard"] = self._release_guard
        self.ledger.insert(grant.identity, fingerprint, reserved, settled=False, origin=origin)
        self.watch.reserve(cid)
        self._issued_steps.add(data["step"])
        direct = self._direct
        if not direct:
            self._pending, self._pending_operation = cid, data["operation"]
        observed_release = "unknown"
        try:
            guard()
            if self._exit:
                self._admission.reserve_action(grant.identity, cid)
                guard()
            if not self._direct and data["operation"] in grant.conditions:
                # The state can change after the decision or while reserving the command.
                require(not self._condition(data["operation"], data["frame"]), "execution.condition_changed")
                guard()
            released = self.device.perform(data["operation"], data["arguments"], self.binding, checkpoint)
            require(phase == "applying" and released in ("confirmed", "not_held"), "execution.release_unknown")
            self.watch.released(cid, released)
            observed_release = released
            # A later takeover must not turn a returned device call into an unknown
            # one. Focus and application state are observed separately by the caller.
            boundary = self.clock_ns()
            require(number(boundary, data["frame"]["timestamp"] + 1), "execution.invalid_boundary")
            self._state += 1
            self._completed_at_ns = boundary
            self._latest = None
            receipt = outcome(cid, "completed", "returned", self._state, "execution.returned",
                              release=released, boundary=boundary)
        except Exception as error:
            code = error.code if isinstance(error, Refused) else "execution.device_error"
            if direct and isinstance(error, Interrupted) and error.release != "unknown":
                self.watch.released(cid, error.release)
            self.watch.observe()
            rejected = phase == "admission" and isinstance(error, Refused) and not isinstance(error, Interrupted)
            if direct and phase == "moving" and isinstance(error, Interrupted):
                from .window_actions import interrupted_approach
                # Both the persisted dispatch checkpoint and the actuator must be before applying.
                # Keep the actual motion phase. A fresh observation is needed before another action.
                if interrupted_approach(data["operation"], error.phase, error.release):
                    rejected = True
                    if code == "window.input_failed":
                        code = "window.pointer_interrupted"
                    try:
                        self.watch.check()
                    except Refused as loss:
                        code = loss.code
            if direct and isinstance(error, Interrupted) and error.release == "not_held":
                from .window_actions import MOVE, SCROLL
                if data["operation"] in (MOVE, SCROLL) and phase == "applying":
                    # The pointer or wheel may have moved. No button or key is held.
                    # Report the interruption, never retry or infer the applied delta.
                    self.watch.released(cid, "not_held")
                    self._latest = None
                    receipt = outcome(cid, "interrupted", phase, self._state, code)
                    self.ledger.finish(grant.identity, receipt, settled=True)
                    return receipt
            if rejected:
                self.watch.released(cid, "not_held")
                self._latest = None
                receipt = outcome(cid, "rejected", phase, self._state, code)
                self.ledger.finish(grant.identity, receipt, settled=True)
                self._pending = self._pending_operation = None
                return receipt
            partial = isinstance(error, Interrupted)
            if not direct or not partial or error.release == "unknown":
                self.watch.stop("execution.uncertain")
            self._latest = None
            if partial:
                self.watch.released(cid, error.release)
            receipt = outcome(cid, "unknown", error.phase if partial else phase, self._state, code,
                              release=error.release if partial else observed_release)
        # A physical receipt never asserts a business outcome.
        settled = direct and receipt["status"] == "completed"
        self.ledger.finish(grant.identity, receipt, settled=settled)
        if settled:
            self._pending = self._pending_operation = None
        return receipt

    def close(self):
        self.watch.stop()
        with self._capture_lane, self._lane:
            if self._closed:
                return
            self._closed = True
            self._resources.close()

    def _closed_owner(self, error_type, error, traceback):
        if self.watch is not None and (self._issued_steps or self._admission):
            self.ledger.close_grant(self.grant.identity, self.watch.report(self.grant.identity, wait=False),
                                    self._pending if error_type is None else None)
            if self._admission and error_type is None:
                self._admission.closed(self.grant.identity)

    def _release_source(self):
        require(self.publisher.close(), "execution.source_cleanup")
